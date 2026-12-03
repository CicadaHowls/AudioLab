#pragma once

#include <cstddef>
#include <stdexcept>
#include <string>
#include <vector>

namespace audiolab::native {

struct NativeBand {
  std::string kind = "peaking";
  double frequency_hz = 1000.0;
  double gain_db = 0.0;
  double q = 1.0;
  bool enabled = true;
};

struct NativeConfig {
  int version = 1;
  std::string profile_name;
  std::string device_id;
  double preamp_db = 0.0;
  std::vector<NativeBand> bands;
  std::string source;
  std::string game_executable;
};

class ConfigLoadError : public std::runtime_error {
 public:
  explicit ConfigLoadError(const std::string& message) : std::runtime_error(message) {}
};

NativeConfig ParseNativeConfigJson(const std::string& json);
NativeConfig LoadNativeConfigFile(const std::string& path);
std::string SerializeNativeConfigJson(const NativeConfig& config);

}  // namespace audiolab::native