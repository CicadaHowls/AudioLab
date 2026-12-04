#pragma once

#include <Unknwn.h>
#include <audioenginebaseapo.h>
#include <baseaudioprocessingobject.h>

#include <atomic>

#include "../../src/config_loader.h"
#include "../../src/engine.h"

namespace audiolab::apo {

// Placeholder CLSID - replace before any real registration.
extern const CLSID CLSID_AudioLabApo;

class AudioLabApo final : public CBaseAudioProcessingObject, public IAudioSystemEffects {
 public:
  explicit AudioLabApo(const APO_REG_PROPERTIES* reg_properties);
  virtual ~AudioLabApo() = default;

  // IUnknown
  STDMETHOD(QueryInterface)(REFIID riid, void** ppvObject) override;
  STDMETHOD_(ULONG, AddRef)() override;
  STDMETHOD_(ULONG, Release)() override;

  // IAudioProcessingObject
  STDMETHOD(GetLatency)(HNSTIME* pTime) override;
  STDMETHOD(Initialize)(UINT32 cbDataSize, BYTE* pbyData) override;
  STDMETHOD(IsInputFormatSupported)(IAudioMediaType* pOppositeFormat, IAudioMediaType* pRequestedInputFormat,
                                    IAudioMediaType** ppSupportedInputFormat) override;
  STDMETHOD(IsOutputFormatSupported)(IAudioMediaType* pOppositeFormat, IAudioMediaType* pRequestedOutputFormat,
                                     IAudioMediaType** ppSupportedOutputFormat) override;

  // IAudioProcessingObjectConfiguration
  STDMETHOD(LockForProcess)(UINT32 u32NumInputConnections, APO_CONNECTION_DESCRIPTOR** ppInputConnections,
                            UINT32 u32NumOutputConnections, APO_CONNECTION_DESCRIPTOR** ppOutputConnections) override;
  STDMETHOD(UnlockForProcess)(void) override;

  // IAudioProcessingObjectRT
  STDMETHOD_(void, APOProcess)(UINT32 u32NumInputConnections, APO_CONNECTION_PROPERTY** ppInputConnections,
                               UINT32 u32NumOutputConnections, APO_CONNECTION_PROPERTY** ppOutputConnections) override;

 protected:
  HRESULT ValidateAndCacheConnectionInfo(UINT32 u32NumInputConnections,
                                         APO_CONNECTION_DESCRIPTOR** ppInputConnections,
                                         UINT32 u32NumOutputConnections,
                                         APO_CONNECTION_DESCRIPTOR** ppOutputConnections) override;

 private:
  std::atomic<ULONG> ref_count_{1};
  audiolab::native::NativeEngine engine_;
  bool locked_ = false;
  bool float32_ = false;
  UINT32 channels_ = 0;
  UINT32 sample_rate_ = 48000;
};

}  // namespace audiolab::apo