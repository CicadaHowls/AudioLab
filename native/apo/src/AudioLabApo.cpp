#include "AudioLabApo.h"

#include <Audioclient.h>
#include <ksmedia.h>
#include <mmreg.h>
#include <propidl.h>

#include <algorithm>
#include <cstring>
#include <vector>

namespace audiolab::apo {

namespace {
bool IsFloat32Format(const WAVEFORMATEX* fmt) {
  if (!fmt) return false;
  if (fmt->wFormatTag == WAVE_FORMAT_IEEE_FLOAT && fmt->wBitsPerSample == 32) return true;
  if (fmt->wFormatTag == WAVE_FORMAT_EXTENSIBLE && fmt->cbSize >= 22) {
    const auto* ext = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(fmt);
    return IsEqualGUID(ext->SubFormat, KSDATAFORMAT_SUBTYPE_IEEE_FLOAT) && fmt->wBitsPerSample == 32;
  }
  return false;
}
}  // namespace

// {B8F7A8E1-8C8D-4D42-9B9A-2A6A2F5A1111}
const CLSID CLSID_AudioLabApo = {0xb8f7a8e1, 0x8c8d, 0x4d42, {0x9b, 0x9a, 0x2a, 0x6a, 0x2f, 0x5a, 0x11, 0x11}};

AudioLabApo::AudioLabApo(const APO_REG_PROPERTIES* reg_properties) : CBaseAudioProcessingObject(reg_properties) {}

STDMETHODIMP AudioLabApo::QueryInterface(REFIID riid, void** ppvObject) {
  if (!ppvObject) return E_POINTER;
  *ppvObject = nullptr;
  if (riid == __uuidof(IUnknown) || riid == __uuidof(IAudioProcessingObject)) {
    *ppvObject = static_cast<IAudioProcessingObject*>(static_cast<CBaseAudioProcessingObject*>(this));
  } else if (riid == __uuidof(IAudioProcessingObjectRT)) {
    *ppvObject = static_cast<IAudioProcessingObjectRT*>(static_cast<CBaseAudioProcessingObject*>(this));
  } else if (riid == __uuidof(IAudioProcessingObjectConfiguration)) {
    *ppvObject = static_cast<IAudioProcessingObjectConfiguration*>(static_cast<CBaseAudioProcessingObject*>(this));
  } else if (riid == __uuidof(IAudioSystemEffects)) {
    *ppvObject = static_cast<IAudioSystemEffects*>(this);
  } else {
    return E_NOINTERFACE;
  }
  AddRef();
  return S_OK;
}

STDMETHODIMP_(ULONG) AudioLabApo::AddRef() { return ++ref_count_; }

STDMETHODIMP_(ULONG) AudioLabApo::Release() {
  ULONG c = --ref_count_;
  if (c == 0) delete this;
  return c;
}

STDMETHODIMP AudioLabApo::GetLatency(HNSTIME* pTime) {
  if (!pTime) return E_POINTER;
  *pTime = 0;
  return S_OK;
}

STDMETHODIMP AudioLabApo::Initialize(UINT32 cbDataSize, BYTE* pbyData) {
  // Scaffold: accept initialization; real implementation should parse APOInitSystemEffects.
  (void)cbDataSize;
  (void)pbyData;
  return S_OK;
}

STDMETHODIMP AudioLabApo::IsInputFormatSupported(IAudioMediaType* /*pOppositeFormat*/,
                                                 IAudioMediaType* pRequestedInputFormat,
                                                 IAudioMediaType** ppSupportedInputFormat) {
  if (ppSupportedInputFormat) *ppSupportedInputFormat = nullptr;
  if (!pRequestedInputFormat) return E_POINTER;
  UNCOMPRESSEDAUDIOFORMAT fmt{};
  if (SUCCEEDED(pRequestedInputFormat->GetUncompressedAudioFormat(&fmt))) {
    if (fmt.guidFormatType == KSDATAFORMAT_SUBTYPE_IEEE_FLOAT && fmt.dwBytesPerSampleContainer == 4) return S_OK;
  }
  return APOERR_FORMAT_NOT_SUPPORTED;
}

STDMETHODIMP AudioLabApo::IsOutputFormatSupported(IAudioMediaType* /*pOppositeFormat*/,
                                                  IAudioMediaType* pRequestedOutputFormat,
                                                  IAudioMediaType** ppSupportedOutputFormat) {
  if (ppSupportedOutputFormat) *ppSupportedOutputFormat = nullptr;
  if (!pRequestedOutputFormat) return E_POINTER;
  UNCOMPRESSEDAUDIOFORMAT fmt{};
  if (SUCCEEDED(pRequestedOutputFormat->GetUncompressedAudioFormat(&fmt))) {
    if (fmt.guidFormatType == KSDATAFORMAT_SUBTYPE_IEEE_FLOAT && fmt.dwBytesPerSampleContainer == 4) return S_OK;
  }
  return APOERR_FORMAT_NOT_SUPPORTED;
}

STDMETHODIMP AudioLabApo::LockForProcess(UINT32 u32NumInputConnections, APO_CONNECTION_DESCRIPTOR** ppInputConnections,
                                         UINT32 u32NumOutputConnections,
                                         APO_CONNECTION_DESCRIPTOR** ppOutputConnections) {
  HRESULT hr = CBaseAudioProcessingObject::LockForProcess(u32NumInputConnections, ppInputConnections,
                                                         u32NumOutputConnections, ppOutputConnections);
  if (SUCCEEDED(hr)) locked_ = true;
  return hr;
}

STDMETHODIMP AudioLabApo::UnlockForProcess(void) {
  locked_ = false;
  return CBaseAudioProcessingObject::UnlockForProcess();
}

HRESULT AudioLabApo::ValidateAndCacheConnectionInfo(UINT32 u32NumInputConnections,
                                                    APO_CONNECTION_DESCRIPTOR** ppInputConnections,
                                                    UINT32 u32NumOutputConnections,
                                                    APO_CONNECTION_DESCRIPTOR** ppOutputConnections) {
  HRESULT hr = CBaseAudioProcessingObject::ValidateAndCacheConnectionInfo(
      u32NumInputConnections, ppInputConnections, u32NumOutputConnections, ppOutputConnections);
  if (FAILED(hr)) return hr;
  if (u32NumInputConnections != 1 || !ppInputConnections || !ppInputConnections[0] || !ppInputConnections[0]->pFormat) {
    return APOERR_NUM_CONNECTIONS_INVALID;
  }
  UNCOMPRESSEDAUDIOFORMAT fmt{};
  hr = ppInputConnections[0]->pFormat->GetUncompressedAudioFormat(&fmt);
  if (FAILED(hr)) return hr;
  float32_ = (fmt.guidFormatType == KSDATAFORMAT_SUBTYPE_IEEE_FLOAT && fmt.dwBytesPerSampleContainer == 4);
  channels_ = fmt.dwSamplesPerFrame;
  sample_rate_ = static_cast<UINT32>(fmt.fFramesPerSecond);
  if (float32_ && channels_ > 0 && sample_rate_ > 0) {
    engine_.Prepare(static_cast<double>(sample_rate_), channels_);
  }
  return S_OK;
}

STDMETHODIMP_(void) AudioLabApo::APOProcess(UINT32 u32NumInputConnections, APO_CONNECTION_PROPERTY** ppInputConnections,
                                           UINT32 u32NumOutputConnections,
                                           APO_CONNECTION_PROPERTY** ppOutputConnections) {
  if (u32NumInputConnections != 1 || u32NumOutputConnections != 1 || !ppInputConnections || !ppOutputConnections ||
      !ppInputConnections[0] || !ppOutputConnections[0]) {
    return;
  }

  auto* in = ppInputConnections[0];
  auto* out = ppOutputConnections[0];
  if (!in->pBuffer || !out->pBuffer) return;

  const UINT32 frames = in->u32ValidFrameCount;
  out->u32ValidFrameCount = frames;
  out->u32BufferFlags = in->u32BufferFlags;

  if (in->pBuffer != out->pBuffer) {
    const size_t bytes = static_cast<size_t>(frames) * channels_ * sizeof(float);
    std::memcpy(reinterpret_cast<void*>(out->pBuffer), reinterpret_cast<const void*>(in->pBuffer), bytes);
  }

  if (!locked_ || !float32_ || channels_ == 0 || frames == 0) return;
  if (in->u32BufferFlags == BUFFER_INVALID) {
    std::memset(reinterpret_cast<void*>(out->pBuffer), 0, static_cast<size_t>(frames) * channels_ * sizeof(float));
    return;
  }

  // Dev scaffold: convert float32<->double for existing engine. Realtime-safe
  // hardening (no heap alloc, in-place float path) is a required next step.
  const size_t samples = static_cast<size_t>(frames) * channels_;
  std::vector<double> tmp(samples);
  auto* fbuf = reinterpret_cast<float*>(out->pBuffer);
  for (size_t i = 0; i < samples; ++i) tmp[i] = fbuf[i];
  engine_.ProcessInterleaved(tmp.data(), frames, channels_, static_cast<double>(sample_rate_));
  for (size_t i = 0; i < samples; ++i) fbuf[i] = static_cast<float>((std::max)(-1.0, (std::min)(1.0, tmp[i])));
}

}  // namespace audiolab::apo