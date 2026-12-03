#include <windows.h>

#include <new>

#include "AudioLabApo.h"

namespace {
volatile LONG g_dll_refs = 0;
HINSTANCE g_hinst = nullptr;

class AudioLabClassFactory : public IClassFactory {
 public:
  STDMETHODIMP QueryInterface(REFIID riid, void** ppv) override {
    if (!ppv) return E_POINTER;
    *ppv = nullptr;
    if (riid == __uuidof(IUnknown) || riid == __uuidof(IClassFactory)) {
      *ppv = static_cast<IClassFactory*>(this);
      AddRef();
      return S_OK;
    }
    return E_NOINTERFACE;
  }
  STDMETHODIMP_(ULONG) AddRef() override { return InterlockedIncrement(&ref_); }
  STDMETHODIMP_(ULONG) Release() override {
    ULONG c = InterlockedDecrement(&ref_);
    if (c == 0) delete this;
    return c;
  }
  STDMETHODIMP CreateInstance(IUnknown* outer, REFIID riid, void** ppv) override {
    if (!ppv) return E_POINTER;
    *ppv = nullptr;
    if (outer) return CLASS_E_NOAGGREGATION;
    auto* apo = new (std::nothrow) audiolab::apo::AudioLabApo(nullptr);
    if (!apo) return E_OUTOFMEMORY;
    HRESULT hr = apo->QueryInterface(riid, ppv);
    apo->Release();
    return hr;
  }
  STDMETHODIMP LockServer(BOOL lock) override {
    if (lock) InterlockedIncrement(&g_dll_refs);
    else InterlockedDecrement(&g_dll_refs);
    return S_OK;
  }

 private:
  volatile LONG ref_ = 1;
};
}  // namespace

BOOL WINAPI DllMain(HINSTANCE hinst, DWORD reason, LPVOID) {
  if (reason == DLL_PROCESS_ATTACH) g_hinst = hinst;
  return TRUE;
}

STDAPI DllCanUnloadNow() { return g_dll_refs == 0 ? S_OK : S_FALSE; }

STDAPI DllGetClassObject(REFCLSID clsid, REFIID riid, void** ppv) {
  if (!ppv) return E_POINTER;
  *ppv = nullptr;
  if (clsid != audiolab::apo::CLSID_AudioLabApo) return CLASS_E_CLASSNOTAVAILABLE;
  auto* factory = new (std::nothrow) AudioLabClassFactory();
  if (!factory) return E_OUTOFMEMORY;
  HRESULT hr = factory->QueryInterface(riid, ppv);
  factory->Release();
  return hr;
}

// Dev scaffold: registration is intentionally minimal and not a full APO endpoint install.
STDAPI DllRegisterServer() { return S_OK; }
STDAPI DllUnregisterServer() { return S_OK; }