// Stands in for OrcaSlicer's STEP reader, which needs OpenCASCADE. The caller hands over a mesh instead.
#ifndef slic3r_Format_STEP_hpp_
#define slic3r_Format_STEP_hpp_
#include <atomic>
#include <functional>
#include <iomanip>
#include <ios>
#include <iostream>
#include <ostream>
#include <string>
#include <vector>
#include <boost/filesystem.hpp>
#include <boost/filesystem/path.hpp>

namespace Slic3r {

class TriangleMesh;
class Model;
class ModelObject;

typedef std::function<void(int load_stage, int current, int total, bool &cancel)> ImportStepProgressFn;
typedef std::function<void(bool isUtf8)> StepIsUtf8Fn;

class Step
{
public:
    enum class Step_Status { LOAD_SUCCESS, LOAD_ERROR, CANCEL, MESH_SUCCESS, MESH_ERROR };
    Step(std::string, ImportStepProgressFn = nullptr, StepIsUtf8Fn = nullptr) {}
    Step_Status load() { return Step_Status::LOAD_ERROR; }
    Step_Status mesh(Model *, bool &, bool, double = 0.003, double = 0.5) { return Step_Status::MESH_ERROR; }
};

} // namespace Slic3r
#endif
