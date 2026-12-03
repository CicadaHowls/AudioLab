#include "AudioLabApo.h"

#include <Audioclient.h>
#include <mmreg.h>
#include <propidl.h>

#include <algorithm>
#include <vector>

namespace audiolab::apo {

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
  return pRequestedInputFormat ? S_OK : E_POINTER;
}

STDMETHODIMP AudioLabApo::IsOutputFormatSupported(IAudioMediaType* /*pOppositeFormat*/,
                                                  IAudioMediaType* pRequestedOutputFormat,
                                                  IAudioMediaType** ppSupportedOutputFormat) {
  if (ppSupportedOutputFormat) *ppSupportedOutputFormat = nullptr;
  return pRequestedOutputFormat ? S_OK : E_POINTER;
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
  return CBaseAudioProcessingObject::ValidateAndCacheConnectionInfo(
      u32NumInputConnections, ppInputConnections, u32NumOutputConnections, ppOutputConnections);
}

STDMETHODIMP_(void) AudioLabApo::APOProcess(UINT32 u32NumInputConnections, APO_CONNECTION_PROPERTY** ppInputConnections,
                                           UINT32 u32NumOutputConnections,
                                           APO_CONNECTION_PROPERTY** ppOutputConnections) {
  // Scaffold only: passthrough for safety. Real APO must handle
  // format negotiation, channel layout, sample-rate changes, and lock-free config.
  if (!locked_ || u32NumInputConnections != 1 || u32NumOutputConnections != 1 || !ppInputConnections ||
      !ppOutputConnections || !ppInputConnections[0] || !ppOutputConnections[0]) {
    return;
  }

  auto* in = ppInputConnections[0];
  auto* out = ppOutputConnections[0];
  if (!in->pBuffer || !out->pBuffer) return;

  const UINT32 frames = in->u32ValidFrameCount;
  out->u32ValidFrameCount = frames;
  out->u32BufferFlags = in->u32BufferFlags;
  if (in->pBuffer == out->pBuffer) {
    return;
  }
  // Placeholder: byte copy; real implementation must use negotiated frame format.
  const size_t bytes = static_cast<size_t>(frames) * 4 * 2;
  std::copy_n(reinterpret_cast<BYTE*>(in->pBuffer), bytes, reinterpret_cast<BYTE*>(out->pBuffer));
}

}  // namespace audiolab::apo