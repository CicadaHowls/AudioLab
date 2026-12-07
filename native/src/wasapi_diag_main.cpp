// Diagnostic only: renders a processed test tone through WASAPI shared mode.
// This is NOT system-wide EQ; it validates the DSP engine in a Windows audio host.

#include <windows.h>

#include <audioclient.h>
#include <mmdeviceapi.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <vector>

#include "config_loader.h"
#include "engine.h"
#include "wasapi_device.h"

#pragma comment(lib, "ole32.lib")

namespace {

constexpr double kPi = 3.14159265358979323846;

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

  if (argc < 2) {
    std::cerr << "usage: audiolab_wasapi_diag <config.json> [seconds] [frequency_hz] [endpoint]\n";
    return 2;
  }

  const double seconds = argc > 2 ? std::stod(argv[2]) : 2.0;
  const double frequency_hz = argc > 3 ? std::stod(argv[3]) : 220.0;
  const std::wstring selector = argc > 4 ? audiolab::native::Widen(argv[4]) : std::wstring();
  ComInit com;
  if (FAILED(com.hr())) {
    std::cerr << "CoInitializeEx failed\n";
    return 1;
  }

  IMMDeviceEnumerator* enumerator = nullptr;
  IMMDevice* device = nullptr;
  IAudioClient* client = nullptr;
  IAudioRenderClient* render = nullptr;
  WAVEFORMATEX* mix = nullptr;
  HANDLE event = nullptr;
  HRESULT hr = CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                                __uuidof(IMMDeviceEnumerator), reinterpret_cast<void**>(&enumerator));
  if (FAILED(hr)) { std::cerr << "MMDeviceEnumerator failed\n"; return 1; }
  hr = audiolab::native::GetRenderDevice(enumerator, selector, &device);
  if (FAILED(hr)) {
    std::cerr << "No active render endpoint matched the requested selector\n";
    goto cleanup;
  }
  std::cout << "Playback device: " << audiolab::native::Narrow(audiolab::native::GetDeviceId(device)) << "\n";
  hr = device->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, reinterpret_cast<void**>(&client));
  if (FAILED(hr)) { std::cerr << "Activate IAudioClient failed\n"; goto cleanup; }
  hr = client->GetMixFormat(&mix);
  if (FAILED(hr) || mix == nullptr) { std::cerr << "GetMixFormat failed\n"; goto cleanup; }
  if (mix->wFormatTag != WAVE_FORMAT_IEEE_FLOAT ||
      (mix->wBitsPerSample != 32 && mix->wBitsPerSample != 64)) {
    // For spike, only handle float mix formats; most shared mode endpoints are float32.
    if (!(mix->wFormatTag == WAVE_FORMAT_EXTENSIBLE)) {
      std::cerr << "Unsupported mix format; expected float\n";
      goto cleanup;
    }
  }

  event = CreateEvent(nullptr, FALSE, FALSE, nullptr);
  if (!event) { std::cerr << "CreateEvent failed\n"; goto cleanup; }
  hr = client->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
                          20 * 10000, 0, mix, nullptr);
  if (FAILED(hr)) { std::cerr << "IAudioClient::Initialize failed\n"; goto cleanup; }
  hr = client->SetEventHandle(event);
  if (FAILED(hr)) { std::cerr << "SetEventHandle failed\n"; goto cleanup; }
  hr = client->GetService(__uuidof(IAudioRenderClient), reinterpret_cast<void**>(&render));
  if (FAILED(hr)) { std::cerr << "GetService IAudioRenderClient failed\n"; goto cleanup; }

  try {
    auto config = LoadNativeConfigFile(argv[1]);
    NativeEngine engine;
    engine.Prepare(static_cast<double>(mix->nSamplesPerSec), mix->nChannels);
    engine.ApplyConfig(config);

    UINT32 buffer_frames = 0;
    hr = client->GetBufferSize(&buffer_frames);
    if (FAILED(hr)) { std::cerr << "GetBufferSize failed\n"; goto cleanup; }

    BYTE* data = nullptr;
    hr = render->GetBuffer(buffer_frames, &data);
    if (FAILED(hr)) { std::cerr << "GetBuffer failed\n"; goto cleanup; }
    memset(data, 0, static_cast<size_t>(buffer_frames) * mix->nBlockAlign);
    render->ReleaseBuffer(buffer_frames, 0);

    hr = client->Start();
    if (FAILED(hr)) { std::cerr << "Start failed\n"; goto cleanup; }

    const UINT32 total_frames = static_cast<UINT32>(seconds * mix->nSamplesPerSec);
    UINT32 written = 0;
    while (written < total_frames) {
      DWORD wait = WaitForSingleObject(event, 2000);
      if (wait != WAIT_OBJECT_0) { std::cerr << "audio event timeout\n"; break; }
      UINT32 padding = 0;
      hr = client->GetCurrentPadding(&padding);
      if (FAILED(hr)) break;
      UINT32 available = buffer_frames - padding;
      if (available == 0) continue;
      UINT32 frames = (std::min)(available, total_frames - written);
      hr = render->GetBuffer(frames, &data);
      if (FAILED(hr)) break;

      std::vector<double> block(static_cast<size_t>(frames) * mix->nChannels, 0.0);
      for (UINT32 f = 0; f < frames; ++f) {
        double t = static_cast<double>(written + f) / mix->nSamplesPerSec;
        double s = 0.05 * std::sin(2.0 * kPi * frequency_hz * t);
        for (UINT32 c = 0; c < mix->nChannels; ++c) block[f * mix->nChannels + c] = s;
      }
      engine.ProcessInterleaved(block.data(), frames, mix->nChannels, static_cast<double>(mix->nSamplesPerSec));

      const bool float32 = mix->wBitsPerSample == 32;
      for (UINT32 i = 0; i < frames * mix->nChannels; ++i) {
        double v = (std::max)(-1.0, (std::min)(1.0, block[i]));
        if (float32) {
          reinterpret_cast<float*>(data)[i] = static_cast<float>(v);
        } else {
          reinterpret_cast<int16_t*>(data)[i] = static_cast<int16_t>(v * 32767.0);
        }
      }
      render->ReleaseBuffer(frames, 0);
      written += frames;
    }

    Sleep(200);
    client->Stop();
    std::cout << "WASAPI diagnostic playback completed\n";
  } catch (const std::exception& ex) {
    std::cerr << "error: " << ex.what() << "\n";
  }

cleanup:
  if (event) CloseHandle(event);
  if (mix) CoTaskMemFree(mix);
  if (render) render->Release();
  if (client) client->Release();
  if (device) device->Release();
  if (enumerator) enumerator->Release();
  return 0;
}