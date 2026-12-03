#pragma once

#include <cstddef>

namespace audiolab::native {

struct BiquadCoefficients {
  double b0 = 1.0;
  double b1 = 0.0;
  double b2 = 0.0;
  double a1 = 0.0;
  double a2 = 0.0;
};

class Biquad {
 public:
  Biquad() = default;
  explicit Biquad(const BiquadCoefficients& coefficients);

  static Biquad Peaking(double sample_rate, double frequency_hz, double gain_db, double q);

  void SetCoefficients(const BiquadCoefficients& coefficients);
  void Reset();
  double ProcessSample(double input);
  void ProcessBuffer(double* samples, std::size_t count);

 private:
  BiquadCoefficients c_{};
  double z1_ = 0.0;
  double z2_ = 0.0;
};

}  // namespace audiolab::native