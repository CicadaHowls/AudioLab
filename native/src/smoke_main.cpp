#include <iostream>
#include <vector>

#include "config_loader.h"
#include "engine.h"

int main(int argc, char** argv) {
  using audiolab::native::LoadNativeConfigFile;
  using audiolab::native::NativeEngine;

  if (argc < 2) {
    std::cerr << "usage: audiolab_native_smoke <config.json> [sample_rate] [channels]\n";
    return 2;
  }

  try {
    const double sample_rate = argc > 2 ? std::stod(argv[2]) : 48000.0;
    const std::size_t channels = argc > 3 ? static_cast<std::size_t>(std::stoul(argv[3])) : 2;
    auto config = LoadNativeConfigFile(argv[1]);
    NativeEngine engine;
    engine.Prepare(sample_rate, channels);
    engine.ApplyConfig(config);

    // Simple smoke signal: impulse across requested channels.
    std::vector<double> samples(channels * 4, 0.0);
    for (std::size_t c = 0; c < channels; ++c) samples[c] = 1.0;
    engine.ProcessInterleaved(samples.data(), 4, channels, sample_rate);
    for (double s : samples) {
      std::cout << s << "\n";
    }
    return 0;
  } catch (const std::exception& ex) {
    std::cerr << "error: " << ex.what() << "\n";
    return 1;
  }
}