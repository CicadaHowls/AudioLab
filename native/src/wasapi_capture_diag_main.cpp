// Diagnostic only: captures default render loopback, processes through NativeEngine,
// and writes processed float32 WAV. NOT system-wide EQ; no driver install.

#include <windows.h>

#include <audioclient.h>
#include <mmdeviceapi.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

#include "config_loader.h"
#include "engine.h"
#include "wasapi_device.h"

#pragma comment(lib, "ole32.lib")

namespace {

struct WavHeader {
  char riff[4] = {'R', 'I', 'F', 'F'};
  uint32_t size = 36;
  char wave[4] = {'W', 'A', 'V', 'E'};
  char fmt[4] = {'f', 'm', 't', ' '};
  uint32_t fmt_size = 16;
  uint16_t audio_format = 3;  // IEEE float
  uint16_t channels = 2;
  uint32_t sample_rate = 48000;
  uint32_t byte_rate = 0;
  uint16_t block_align = 0;
  uint16_t bits_per_sample = 32;
  char data[4] = {'d', 'a', 't', 'a'};
  uint32_t data_size = 0;
};

void WriteWav(const std::string& path, const std::vector<float>& samples, uint32_t sample_rate, uint16_t channels) {
  WavHeader h;
  h.channels = channels;
  h.sample_rate = sample_rate;
  h.bits_per_sample = 32;
  h.block_align = static_cast<uint16_t>(channels * sizeof(float));
  h.byte_rate = sample_rate * h.block_align;
  h.data_size = static_cast<uint32_t>(samples.size() * sizeof(float));
  h.size = 36 + h.data_size;
  std::ofstream out(path, std::ios::binary);
  out.write(reinterpret_cast<const char*>(&h), sizeof(h));
  out.write(reinterpret_cast<const char*>(samples.data()), h.data_size);
}

class ComInit {
 public:
  ComInit() : hr_(CoInitializeEx(nullptr, COINIT_MULTITHREADED)) {}
  ~ComInit() { if (SUCCEEDED(hr_)) CoUninitialize(); }
  HRESULT hr() const { return hr_; }
 private:
  HRESULT hr_;
};

}  // namespace

int main(int argc, char** argv) {
  using audiolab::native::LoadNativeConfigFile;
  using audiolab::native::NativeEngine;

  if (argc < 3) {
    std::cerr << "usage: audiolab_capture_diag <config.json> <output.wav> [seconds] [endpoint]\n";
    return 2;
  }
  const std::string config_path = argv[1];
  const std::string output_path = argv[2];
  const double seconds = argc > 3 ? std::stod(argv[3]) : 5.0;
  const std::wstring selector = argc > 4 ? audiolab::native::Widen(argv[4]) : std::wstring();

  ComInit com;
  if (FAILED(com.hr())) { std::cerr << "CoInitializeEx failed\n"; return 1; }

  IMMDeviceEnumerator* enumerator = nullptr;
  IMMDevice* device = nullptr;
  IAudioClient* client = nullptr;
  IAudioCaptureClient* capture = nullptr;
  WAVEFORMATEX* mix = nullptr;
  HANDLE event = nullptr;
  std::vector<float> processed;
  HRESULT hr = CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                                __uuidof(IMMDeviceEnumerator), reinterpret_cast<void**>(&enumerator));
  if (FAILED(hr)) { std::cerr << "MMDeviceEnumerator failed\n"; return 1; }
  hr = audiolab::native::GetRenderDevice(enumerator, selector, &device);
  if (FAILED(hr)) {
    std::cerr << "No active render endpoint matched the requested selector\n";
    goto cleanup;
  }
  std::cout << "Capture device: " << audiolab::native::Narrow(audiolab::native::GetDeviceId(device)) << "\n";
  hr = device->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, reinterpret_cast<void**>(&client));
  if (FAILED(hr)) { std::cerr << "Activate IAudioClient failed\n"; goto cleanup; }
  hr = client->GetMixFormat(&mix);
  if (FAILED(hr) || !mix) { std::cerr << "GetMixFormat failed\n"; goto cleanup; }

  event = CreateEvent(nullptr, FALSE, FALSE, nullptr);
  if (!event) { std::cerr << "CreateEvent failed\n"; goto cleanup; }
  hr = client->Initialize(AUDCLNT_SHAREMODE_SHARED,
                          AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
                          20 * 10000, 0, mix, nullptr);
  if (FAILED(hr)) { std::cerr << "IAudioClient::Initialize(loopback) failed: " << std::hex << hr << std::dec << "\n"; goto cleanup; }
  hr = client->SetEventHandle(event);
  if (FAILED(hr)) { std::cerr << "SetEventHandle failed\n"; goto cleanup; }
  hr = client->GetService(__uuidof(IAudioCaptureClient), reinterpret_cast<void**>(&capture));
  if (FAILED(hr)) { std::cerr << "GetService IAudioCaptureClient failed\n"; goto cleanup; }

  try {
    auto config = LoadNativeConfigFile(config_path);
    NativeEngine engine;
    engine.Prepare(static_cast<double>(mix->nSamplesPerSec), mix->nChannels);
    engine.ApplyConfig(config);

    const UINT32 target_frames = static_cast<UINT32>(seconds * mix->nSamplesPerSec);
    UINT32 captured_frames = 0;
    hr = client->Start();
    if (FAILED(hr)) { std::cerr << "Start failed\n"; goto cleanup; }

    while (captured_frames < target_frames) {
      DWORD wait = WaitForSingleObject(event, 2000);
      if (wait != WAIT_OBJECT_0) { std::cerr << "capture event timeout\n"; break; }
      UINT32 packet = 0;
      hr = capture->GetNextPacketSize(&packet);
      if (FAILED(hr)) break;
      while (packet != 0) {
        BYTE* data = nullptr;
        UINT32 frames = 0;
        DWORD flags = 0;
        hr = capture->GetBuffer(&data, &frames, &flags, nullptr, nullptr);
        if (FAILED(hr)) break;

        std::vector<float> block(static_cast<size_t>(frames) * mix->nChannels, 0.0f);
        if (!(flags & AUDCLNT_BUFFERFLAGS_SILENT) && data) {
          if (mix->wBitsPerSample == 32) {
            std::memcpy(block.data(), data, block.size() * sizeof(float));
          } else if (mix->wBitsPerSample == 16) {
            auto* src = reinterpret_cast<int16_t*>(data);
            for (size_t i = 0; i < block.size(); ++i) block[i] = src[i] / 32768.0f;
          }
        }

        engine.ProcessInterleavedFloat(block.data(), frames, mix->nChannels, static_cast<double>(mix->nSamplesPerSec));
        processed.insert(processed.end(), block.begin(), block.end());
        captured_frames += frames;

        capture->ReleaseBuffer(frames);
        hr = capture->GetNextPacketSize(&packet);
        if (FAILED(hr)) break;
      }
    }
    client->Stop();
    WriteWav(output_path, processed, mix->nSamplesPerSec, static_cast<uint16_t>(mix->nChannels));
    std::cout << "Wrote processed loopback capture: " << output_path << " (" << captured_frames << " frames)\n";
  } catch (const std::exception& ex) {
    std::cerr << "error: " << ex.what() << "\n";
  }

cleanup:
  if (event) CloseHandle(event);
  if (mix) CoTaskMemFree(mix);
  if (capture) capture->Release();
  if (client) client->Release();
  if (device) device->Release();
  if (enumerator) enumerator->Release();
  return 0;
}