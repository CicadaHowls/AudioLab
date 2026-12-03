#pragma once

#include <cstddef>
#include <vector>

#include "biquad.h"
#include "config_loader.h"

namespace audiolab::native {

class NativeEngine {
 public:
  void ApplyConfig(const NativeConfig& config);
  void Reset();

  void ProcessInterleaved(double* samples, std::size_t frame_count, std::size_t channels);

  const NativeConfig& config() const { return config_; }

 private:
  struct ChannelState {
    std::vector<Biquad> filters;
  };

  NativeConfig config_{};
  std::vector<ChannelState> channels_;
};

}  // namespace audiolab::native