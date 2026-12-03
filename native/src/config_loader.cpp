#include "config_loader.h"

#include <cctype>
#include <cmath>
#include <fstream>
#include <sstream>
#include <stdexcept>

namespace audiolab::native {

namespace {

struct Parser {
  const std::string& s;
  std::size_t i = 0;

  explicit Parser(const std::string& input) : s(input) {}

  void SkipWs() {
    while (i < s.size() && std::isspace(static_cast<unsigned char>(s[i])) != 0) ++i;
  }

  char Peek() {
    SkipWs();
    if (i >= s.size()) throw ConfigLoadError("unexpected end of JSON");
    return s[i];
  }

  bool Consume(char c) {
    SkipWs();
    if (i < s.size() && s[i] == c) {
      ++i;
      return true;
    }
    return false;
  }

  void Expect(char c) {
    if (!Consume(c)) {
      throw ConfigLoadError(std::string("expected '") + c + "'");
    }
  }

  std::string ParseString() {
    Expect('"');
    std::string out;
    while (i < s.size()) {
      char c = s[i++];
      if (c == '"') return out;
      if (c == '\\') {
        if (i >= s.size()) throw ConfigLoadError("invalid escape");
        char e = s[i++];
        switch (e) {
          case '"': out.push_back('"'); break;
          case '\\': out.push_back('\\'); break;
          case '/': out.push_back('/'); break;
          case 'b': out.push_back('\b'); break;
          case 'f': out.push_back('\f'); break;
          case 'n': out.push_back('\n'); break;
          case 'r': out.push_back('\r'); break;
          case 't': out.push_back('\t'); break;
          default: throw ConfigLoadError("unsupported escape sequence");
        }
      } else {
        out.push_back(c);
      }
    }
    throw ConfigLoadError("unterminated string");
  }

  double ParseNumber() {
    SkipWs();
    std::size_t start = i;
    if (i < s.size() && (s[i] == '-' || s[i] == '+')) ++i;
    bool any = false;
    while (i < s.size() && std::isdigit(static_cast<unsigned char>(s[i])) != 0) { ++i; any = true; }
    if (i < s.size() && s[i] == '.') {
      ++i;
      while (i < s.size() && std::isdigit(static_cast<unsigned char>(s[i])) != 0) { ++i; any = true; }
    }
    if (i < s.size() && (s[i] == 'e' || s[i] == 'E')) {
      ++i;
      if (i < s.size() && (s[i] == '+' || s[i] == '-')) ++i;
      bool exp_any = false;
      while (i < s.size() && std::isdigit(static_cast<unsigned char>(s[i])) != 0) { ++i; exp_any = true; }
      if (!exp_any) throw ConfigLoadError("invalid number exponent");
    }
    if (!any) throw ConfigLoadError("expected number");
    try {
      return std::stod(s.substr(start, i - start));
    } catch (...) {
      throw ConfigLoadError("invalid number");
    }
  }

  bool ParseBool() {
    SkipWs();
    if (s.compare(i, 4, "true") == 0) { i += 4; return true; }
    if (s.compare(i, 5, "false") == 0) { i += 5; return false; }
    throw ConfigLoadError("expected boolean");
  }

  void ParseNull() {
    SkipWs();
    if (s.compare(i, 4, "null") == 0) { i += 4; return; }
    throw ConfigLoadError("expected null");
  }
};

void CheckRange(double value, const char* field, double low, double high) {
  if (!std::isfinite(value) || value < low || value > high) {
    throw ConfigLoadError(std::string(field) + " out of range");
  }
}

std::string JsonEscape(const std::string& in) {
  std::ostringstream out;
  for (char c : in) {
    switch (c) {
      case '"': out << "\\\""; break;
      case '\\': out << "\\\\"; break;
      case '\n': out << "\\n"; break;
      case '\r': out << "\\r"; break;
      case '\t': out << "\\t"; break;
      default: out << c; break;
    }
  }
  return out.str();
}

}  // namespace

NativeConfig ParseNativeConfigJson(const std::string& json) {
  Parser p(json);
  p.Expect('{');
  NativeConfig cfg;
  bool seen_version = false;
  while (!p.Consume('}')) {
    std::string key = p.ParseString();
    p.Expect(':');
    if (key == "version") {
      cfg.version = static_cast<int>(p.ParseNumber());
      seen_version = true;
    } else if (key == "profile_name") {
      cfg.profile_name = p.ParseString();
    } else if (key == "device_id") {
      cfg.device_id = p.ParseString();
    } else if (key == "preamp_db") {
      cfg.preamp_db = p.ParseNumber();
    } else if (key == "source") {
      cfg.source = p.ParseString();
    } else if (key == "game_executable") {
      cfg.game_executable = p.ParseString();
    } else if (key == "bands") {
      p.Expect('[');
      while (!p.Consume(']')) {
        p.Expect('{');
        NativeBand band;
        while (!p.Consume('}')) {
          std::string bkey = p.ParseString();
          p.Expect(':');
          if (bkey == "kind") band.kind = p.ParseString();
          else if (bkey == "frequency_hz") band.frequency_hz = p.ParseNumber();
          else if (bkey == "gain_db") band.gain_db = p.ParseNumber();
          else if (bkey == "q") band.q = p.ParseNumber();
          else if (bkey == "enabled") band.enabled = p.ParseBool();
          else {
            if (p.Peek() == '"') p.ParseString();
            else if (p.Peek() == '{') { int depth = 0; do { char c=p.Peek(); if(c=='{')depth++; if(c=='}')depth--; ++p.i; } while(depth>0); }
            else if (p.Peek() == '[') { int depth = 0; do { char c=p.Peek(); if(c=='[')depth++; if(c==']')depth--; ++p.i; } while(depth>0); }
            else if (p.Peek() == 't' || p.Peek() == 'f') p.ParseBool();
            else if (p.Peek() == 'n') p.ParseNull();
            else p.ParseNumber();
          }
          p.Consume(',');
        }
        cfg.bands.push_back(band);
        p.Consume(',');
      }
    } else {
      // Ignore unknown top-level keys for forward compatibility.
      char c = p.Peek();
      if (c == '"') p.ParseString();
      else if (c == '{') { int depth = 0; do { char ch=p.Peek(); if(ch=='{')depth++; if(ch=='}')depth--; ++p.i; } while(depth>0); }
      else if (c == '[') { int depth = 0; do { char ch=p.Peek(); if(ch=='[')depth++; if(ch==']')depth--; ++p.i; } while(depth>0); }
      else if (c == 't' || c == 'f') p.ParseBool();
      else if (c == 'n') p.ParseNull();
      else p.ParseNumber();
    }
    p.Consume(',');
  }
  p.SkipWs();
  if (p.i != p.s.size()) throw ConfigLoadError("trailing JSON content");
  if (!seen_version || cfg.version != 1) throw ConfigLoadError("unsupported config version");
  CheckRange(cfg.preamp_db, "preamp_db", -60.0, 12.0);
  for (const auto& band : cfg.bands) {
    if (band.kind != "peaking") throw ConfigLoadError("unsupported band kind");
    CheckRange(band.frequency_hz, "frequency_hz", 20.0, 20000.0);
    CheckRange(band.gain_db, "gain_db", -12.0, 12.0);
    CheckRange(band.q, "q", 0.1, 10.0);
  }
  return cfg;
}

NativeConfig LoadNativeConfigFile(const std::string& path) {
  std::ifstream in(path, std::ios::binary);
  if (!in) throw ConfigLoadError("could not open config file");
  std::ostringstream ss;
  ss << in.rdbuf();
  return ParseNativeConfigJson(ss.str());
}

std::string SerializeNativeConfigJson(const NativeConfig& config) {
  std::ostringstream out;
  out << "{\n";
  out << "  \"version\": " << config.version << ",\n";
  out << "  \"profile_name\": \"" << JsonEscape(config.profile_name) << "\",\n";
  out << "  \"device_id\": \"" << JsonEscape(config.device_id) << "\",\n";
  out << "  \"preamp_db\": " << config.preamp_db << ",\n";
  out << "  \"source\": \"" << JsonEscape(config.source) << "\",\n";
  out << "  \"game_executable\": \"" << JsonEscape(config.game_executable) << "\",\n";
  out << "  \"bands\": [\n";
  for (std::size_t i = 0; i < config.bands.size(); ++i) {
    const auto& b = config.bands[i];
    out << "    {\"kind\": \"" << JsonEscape(b.kind) << "\", \"frequency_hz\": " << b.frequency_hz
        << ", \"gain_db\": " << b.gain_db << ", \"q\": " << b.q
        << ", \"enabled\": " << (b.enabled ? "true" : "false") << "}";
    if (i + 1 < config.bands.size()) out << ",";
    out << "\n";
  }
  out << "  ]\n";
  out << "}\n";
  return out.str();
}

}  // namespace audiolab::native