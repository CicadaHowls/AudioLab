#pragma once

// Small helpers shared by the WASAPI diagnostic hosts: resolve an optional
// endpoint selector (a substring of the endpoint id) to a render device.
// Kept header-only so the diagnostics stay easy to build.

#include <windows.h>

#include <mmdeviceapi.h>

#include <cwctype>
#include <string>

namespace audiolab::native {

inline std::wstring Widen(const char* text) {
  std::wstring out;
  if (!text) return out;
  int length = MultiByteToWideChar(CP_ACP, 0, text, -1, nullptr, 0);
  if (length <= 1) return out;
  out.resize(static_cast<size_t>(length - 1));
  MultiByteToWideChar(CP_ACP, 0, text, -1, out.data(), length);
  return out;
}

inline std::string Narrow(const std::wstring& text) {
  if (text.empty()) return {};
  int length = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, nullptr, 0, nullptr, nullptr);
  if (length <= 1) return {};
  std::string out(static_cast<size_t>(length - 1), '\0');
  WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, out.data(), length, nullptr, nullptr);
  return out;
}

inline bool ContainsInsensitive(const std::wstring& haystack, const std::wstring& needle) {
  if (needle.empty()) return true;
  auto lower = [](std::wstring value) {
    for (auto& c : value) c = static_cast<wchar_t>(std::towlower(c));
    return value;
  };
  return lower(haystack).find(lower(needle)) != std::wstring::npos;
}

inline std::wstring GetDeviceId(IMMDevice* device) {
  LPWSTR raw = nullptr;
  std::wstring id;
  if (device && SUCCEEDED(device->GetId(&raw)) && raw) {
    id = raw;
    CoTaskMemFree(raw);
  }
  return id;
}

// Empty/"default"/"-" selects the default console render endpoint. Otherwise
// the selector is matched, case-insensitively, against active endpoint ids.
inline HRESULT GetRenderDevice(IMMDeviceEnumerator* enumerator, const std::wstring& selector,
                               IMMDevice** device) {
  if (!enumerator || !device) return E_POINTER;
  if (selector.empty() || selector == L"-" || selector == L"default") {
    return enumerator->GetDefaultAudioEndpoint(eRender, eConsole, device);
  }
  IMMDeviceCollection* collection = nullptr;
  HRESULT hr = enumerator->EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE, &collection);
  if (FAILED(hr) || !collection) return hr;
  UINT count = 0;
  collection->GetCount(&count);
  HRESULT result = HRESULT_FROM_WIN32(ERROR_NOT_FOUND);
  for (UINT i = 0; i < count; ++i) {
    IMMDevice* candidate = nullptr;
    if (FAILED(collection->Item(i, &candidate)) || !candidate) continue;
    if (ContainsInsensitive(GetDeviceId(candidate), selector)) {
      *device = candidate;
      result = S_OK;
      break;
    }
    candidate->Release();
  }
  collection->Release();
  return result;
}

}  // namespace audiolab::native
