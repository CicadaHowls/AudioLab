#include "engine.h"

#include <algorithm>
#include <cmath>

namespace audiolab::native {

void NativeEngine::ApplyConfig(const NativeConfig& config) {
  config_ = config;
  for (auto& ch : channels_) {
    ch.filters.clear();
  }
}

void NativeEngine::Reset() {
  for (auto& ch : channels_) {
    for (auto& filter : ch.filters) filter.Reset();
  }
}

void NativeEngine::ProcessInterleaved(double* samples, std::size_t frame_count, std::size_t channels) {
  if (samples == nullptr || frame_count == 0 || channels == 0) return;
  if (channels_.size() != channels) {
    channels_.assign(channels, ChannelState{});
  }

  const double preamp = std::pow(10.0, config_.preamp_db / 20.0);
  for (std::size_t c = 0; c < channels; ++c) {
    auto& state = channels_[c];
    state.filters.clear();
    state.filters.reserve(config_.bands.size());
    for (const auto& band : config_.bands) {
      if (!band.enabled || band.gain_db == 0.0) continue;
      // Spike prototype assumes 48k until host integration negotiates format.
      state.filters.push_back(Biquad::Peaking(48000.0, band.frequency_hz, band.gain_db, band.q));
    }
    for (std::size_t f = 0; f < frame_count; ++f) {
      double value = samples[f * channels + c] * preamp;
      for (auto& filter : state.filters) {
        value = filter.ProcessSample(value);
      }
      // Safety guard only; real engine needs proper headroom/limiter strategy.
      samples[f * channels + c] = std::clamp(value, -1.0, 1.0);
    }
  }
}

}  // namespace audiolab::native