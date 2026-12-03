#include <iostream>
#include <vector>

#include "config_loader.h"
#include "engine.h"

int main(int argc, char** argv) {
  using audiolab::native::LoadNativeConfigFile;
  using audiolab::native::NativeEngine;

  if (argc < 2) {
    std::cerr << "usage: audiolab_native_smoke <config.json>\n";
    return 2;
  }

  try {
    auto config = LoadNativeConfigFile(argv[1]);
    NativeEngine engine;
    engine.ApplyConfig(config);

    // Simple smoke signal: impulse in stereo.
    std::vector<double> samples = {1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0};
    engine.ProcessInterleaved(samples.data(), 4, 2);
    for (double s : samples) {
      std::cout << s << "\n";
    }
    return 0;
  } catch (const std::exception& ex) {
    std::cerr << "error: " << ex.what() << "\n";
    return 1;
  }
}