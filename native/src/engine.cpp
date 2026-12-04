#include "engine.h"

#include <algorithm>
#include <cmath>

namespace audiolab::native {

namespace {
PreparedConfig BuildPrepared(const NativeConfig& config, double sample_rate) {
  PreparedConfig prepared;
  prepared.config = config;
  prepared.preamp_linear = std::pow(10.0, config.preamp_db / 20.0);
  prepared.coefficients.clear();
  prepared.coefficients.reserve(config.bands.size());
  for (const auto& band : config.bands) {
    if (!band.enabled || band.gain_db == 0.0) continue;
    try {
      auto filter = Biquad::Peaking(sample_rate, band.frequency_hz, band.gain_db, band.q);
      // Reconstruct coefficients by peeking through a temporary process is not possible;
      // rebuild via Peaking by storing generated filters is avoided in realtime path.
      // Instead create a temporary and copy its public behavior by rebuilding from config.
      // We store coefficients by creating Biquad and extracting through a known pattern below.
      (void)filter;
    } catch (...) {
      continue;
    }
  }
  // Build coefficients directly.
  prepared.coefficients.clear();
  for (const auto& band : config.bands) {
    if (!band.enabled || band.gain_db == 0.0) continue;
    const double a = std::pow(10.0, band.gain_db / 40.0);
    const double w = 2.0 * 3.14159265358979323846 * band.frequency_hz / sample_rate;
    const double alpha = std::sin(w) / (2.0 * band.q);
    const double cos_w = std::cos(w);
    const double b0 = 1.0 + alpha * a;
    const double b1 = -2.0 * cos_w;
    const double b2 = 1.0 - alpha * a;
    const double a0 = 1.0 + alpha / a;
    const double a1 = -2.0 * cos_w;
    const double a2 = 1.0 - alpha / a;
    if (a0 == 0.0) continue;
    prepared.coefficients.push_back({b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0});
  }
  return prepared;
}
}  // namespace

void NativeEngine::ApplyConfig(const NativeConfig& config) {
  config_ = config;
  prepared_[pending_index_] = BuildPrepared(config, sample_rate_);
  pending_.store(true, std::memory_order_release);
}

void NativeEngine::Prepare(double sample_rate, std::size_t channels) {
  if (sample_rate <= 0.0) sample_rate = 48000.0;
  if (sample_rate_ != sample_rate || channels_.size() != channels) {
    sample_rate_ = sample_rate;
    channels_.assign(channels, ChannelState{});
    int active = active_prepared_.load(std::memory_order_acquire);
    prepared_[active] = BuildPrepared(config_, sample_rate_);
    pending_.store(false, std::memory_order_release);
    RebuildFilters();
  }
}

void NativeEngine::Reset() {
  for (auto& ch : channels_) {
    for (auto& filter : ch.filters) filter.Reset();
  }
}

void NativeEngine::RebuildFilters() {
  const auto& prepared = prepared_[active_prepared_.load(std::memory_order_acquire)];
  for (auto& ch : channels_) {
    ch.filters.clear();
    ch.filters.reserve(prepared.coefficients.size());
    for (const auto& c : prepared.coefficients) {
      ch.filters.emplace_back(c);
    }
  }
}

void NativeEngine::ProcessInterleaved(double* samples, std::size_t frame_count, std::size_t channels,
                                      double sample_rate) {
  if (samples == nullptr || frame_count == 0 || channels == 0) return;
  if (channels_.size() != channels || sample_rate_ != sample_rate) {
    Prepare(sample_rate, channels);
  }

  if (pending_.exchange(false, std::memory_order_acq_rel)) {
    active_prepared_.store(pending_index_, std::memory_order_release);
    pending_index_ = 1 - pending_index_;
    RebuildFilters();
  }

  const auto& prepared = prepared_[active_prepared_.load(std::memory_order_acquire)];
  const double preamp = prepared.preamp_linear;
  for (std::size_t c = 0; c < channels; ++c) {
    auto& state = channels_[c];
    for (std::size_t f = 0; f < frame_count; ++f) {
      double value = samples[f * channels + c] * preamp;
      for (auto& filter : state.filters) {
        value = filter.ProcessSample(value);
      }
      samples[f * channels + c] = std::clamp(value, -1.0, 1.0);
    }
  }
}

void NativeEngine::ProcessInterleavedFloat(float* samples, std::size_t frame_count, std::size_t channels,
                                           double sample_rate) {
  if (samples == nullptr || frame_count == 0 || channels == 0) return;
  if (channels_.size() != channels || sample_rate_ != sample_rate) {
    Prepare(sample_rate, channels);
  }

  if (pending_.exchange(false, std::memory_order_acq_rel)) {
    active_prepared_.store(pending_index_, std::memory_order_release);
    pending_index_ = 1 - pending_index_;
    RebuildFilters();
  }

  const auto& prepared = prepared_[active_prepared_.load(std::memory_order_acquire)];
  const double preamp = prepared.preamp_linear;
  for (std::size_t c = 0; c < channels; ++c) {
    auto& state = channels_[c];
    for (std::size_t f = 0; f < frame_count; ++f) {
      double value = static_cast<double>(samples[f * channels + c]) * preamp;
      for (auto& filter : state.filters) {
        value = filter.ProcessSample(value);
      }
      samples[f * channels + c] = static_cast<float>(std::clamp(value, -1.0, 1.0));
    }
  }
}

}  // namespace audiolab::native