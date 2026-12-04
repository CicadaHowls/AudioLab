#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <vector>

#include "biquad.h"
#include "config_loader.h"

namespace audiolab::native {

struct PreparedConfig {
  NativeConfig config{};
  double preamp_linear = 1.0;
  std::vector<BiquadCoefficients> coefficients;
};

class NativeEngine {
 public:
  void ApplyConfig(const NativeConfig& config);
  void Reset();

  // Realtime-safe after Prepare(sample_rate, channels) has been called for the
  // current format. Applies any pending config at buffer boundary.
  void ProcessInterleaved(double* samples, std::size_t frame_count, std::size_t channels,
                          double sample_rate);
  void ProcessInterleavedFloat(float* samples, std::size_t frame_count, std::size_t channels,
                               double sample_rate);

  // Preallocates channel/filter state for the negotiated host format.
  void Prepare(double sample_rate, std::size_t channels);

  const NativeConfig& config() const { return config_; }
  double sample_rate() const { return sample_rate_; }
  std::size_t channels() const { return channels_.size(); }

 private:
  struct ChannelState {
    std::vector<Biquad> filters;
  };

  void RebuildFilters();

  NativeConfig config_{};
  PreparedConfig prepared_[2]{};
  std::atomic<int> active_prepared_{0};
  std::atomic<bool> pending_{false};
  int pending_index_ = 1;
  double sample_rate_ = 48000.0;
  std::vector<ChannelState> channels_;
};

}  // namespace audiolab::native