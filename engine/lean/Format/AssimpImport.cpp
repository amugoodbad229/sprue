// Not part of this build: textured models need another library.
#include "AssimpImport.hpp"
namespace Slic3r {
bool load_assimp_textured_model(const std::string &, TexturedMesh &, std::string *message)
{
    if (message) *message = "Textured models are not read by this build";
    return false;
}
} // namespace Slic3r
