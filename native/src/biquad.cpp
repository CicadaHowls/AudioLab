#include "biquad.h"

#include <cmath>
#include <stdexcept>

namespace audiolab::native {

namespace {
constexpr double kPi = 3.14159265358979323846;
}

Biquad::Biquad(const BiquadCoefficients& coefficients) { SetCoefficients(coefficients); }

Biquad Biquad::Peaking(double sample_rate, double frequency_hz, double gain_db, double q) {
  if (sample_rate <= 0.0 || q <= 0.0 || frequency_hz <= 0.0 || frequency_hz >= sample_rate / 2.0) {
    throw std::invalid_argument("invalid peaking filter parameters");
  }
  const double a = std::pow(10.0, gain_db / 40.0);
  const double w = 2.0 * kPi * frequency_hz / sample_rate;
  const double alpha = std::sin(w) / (2.0 * q);
  const double cos_w = std::cos(w);
  const double b0 = 1.0 + alpha * a;
  const double b1 = -2.0 * cos_w;
  const double b2 = 1.0 - alpha * a;
  const double a0 = 1.0 + alpha / a;
  const double a1 = -2.0 * cos_w;
  const double a2 = 1.0 - alpha / a;
  return Biquad({b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0});
}

void Biquad::SetCoefficients(const BiquadCoefficients& coefficients) {
  c_ = coefficients;
  Reset();
}

void Biquad::Reset() {
  z1_ = 0.0;
  z2_ = 0.0;
}

double Biquad::ProcessSample(double input) {
  const double out = c_.b0 * input + z1_;
  z1_ = c_.b1 * input - c_.a1 * out + z2_;
  z2_ = c_.b2 * input - c_.a2 * out;
  return out;
}

void Biquad::ProcessBuffer(double* samples, std::size_t count) {
  for (std::size_t i = 0; i < count; ++i) {
    samples[i] = ProcessSample(samples[i]);
  }
}

}  // namespace audiolab::native