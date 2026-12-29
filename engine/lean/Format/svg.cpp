// Not part of this build: raising a drawing into a solid needs OpenCASCADE.
#include "svg.hpp"
namespace Slic3r {
bool load_svg(const char *, Model *, std::string &message) { message = "SVG files are not read by this build"; return false; }
} // namespace Slic3r
