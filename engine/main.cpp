// ovslice: slices meshes into G-code with OrcaSlicer's engine, following the steps of OrcaSlicer's own command line.
//
//   ovslice --machine m.json --process p.json --filament f.json --out part.gcode [--statistics s.json] [--moves m.bin] [--copies 2] [--zone z.stl --zone-infill 30] part.stl ...
//
// --zone: closed bodies in the place of the part in its file; the infill inside them gets a density of its own. It may be given again: where zones overlap, the last one counts.
// The three JSON files are complete presets: every value they inherit is already filled in.
// It prints one JSON object. The exit code is 0 for a good slice, 1 when the engine refused, 2 for wrong arguments.
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#define NANOSVG_IMPLEMENTATION  // the engine only declares its SVG reader
#include <nanosvg/nanosvg.h>
#include <libslic3r/libslic3r.h>
#include <libslic3r/ExtrusionEntity.hpp>
#include <libslic3r/GCode/GCodeProcessor.hpp>
#include <libslic3r/GCode/GCodeStatistics.hpp>
#include <libslic3r/Model.hpp>
#include <libslic3r/ModelArrange.hpp>
#include <libslic3r/Print.hpp>
#include <libslic3r/PrintConfig.hpp>
#include <libslic3r/Utils.hpp>
#include <nlohmann/json.hpp>
#include <boost/dll/runtime_symbol_info.hpp>
#include <boost/filesystem.hpp>
#include <boost/nowide/args.hpp>
#include <boost/nowide/fstream.hpp>
#include <boost/nowide/iostream.hpp>
#include <map>
#include <mutex>
#include <string>
#include <vector>

using namespace Slic3r;

// Values a preset leaves out and that must stay empty instead of becoming the engine's own defaults.
static const std::vector<std::string> MACHINE_GCODE = {"change_filament_gcode", "layer_change_gcode", "machine_end_gcode", "machine_pause_gcode",
    "machine_start_gcode", "template_custom_gcode", "printing_by_object_gcode", "before_layer_change_gcode", "time_lapse_gcode", "wrapping_detection_gcode"};

static DynamicPrintConfig preset(const std::string &file)
{
    DynamicPrintConfig config;
    std::map<std::string, std::string> names;
    std::string reason;
    config.load_from_json(file, ForwardCompatibilitySubstitutionRule::EnableSilent, names, reason);
    if (!reason.empty())
        throw RuntimeError(file + ": " + reason);
    config.normalize_fdm();
    return config;
}

static DynamicPrintConfig settings(const std::string &machine, const std::string &process, const std::string &filament)
{
    DynamicPrintConfig config = preset(machine), spool = preset(filament);
    for (const std::string &key : MACHINE_GCODE)
        config.option<ConfigOptionString>(key, true);
    config.apply(preset(process), true);
    for (const char *key : {"filament_start_gcode", "filament_end_gcode"})
        if (auto *lines = spool.option<ConfigOptionStrings>(key, true); lines->values.empty())
            lines->values.resize(1);
    for (const std::string &key : spool.keys())  // a single value in a filament preset says something about the preset itself
        if (spool.option(key)->is_vector() && key.rfind("compatible_", 0) != 0 && key != "filament_settings_id")
            config.set_key_value(key, spool.option(key)->clone());
    auto &kinds = config.option<ConfigOptionStrings>("filament_extruder_variant", true)->values;
    if (kinds.empty())
        kinds.push_back(get_extruder_variant_string(etDirectDrive, nvtStandard));
    config.option<ConfigOptionInts>("filament_self_index", true)->values.assign(kinds.size(), 1);
    config.normalize_fdm();
    config.option<ConfigOptionEnum<PrinterTechnology>>("printer_technology", true)->value = ptFFF;
    FullPrintConfig full;
    full.apply(config, true);
    config.apply(full, true);
    ensure_filament_variant_columns(config, 1);
    normalize_filament_values_to_variants(config);
    config.option<ConfigOptionInts>("filament_map", true)->values.assign(1, 1);
    if (const auto wrong = config.validate(true); !wrong.empty())
        throw RuntimeError(wrong.begin()->first + ": " + wrong.begin()->second);
    return config;
}

static void place(Model &model, const DynamicPrintConfig &config, int copies)
{
    model.add_default_instances();
    for (ModelObject *object : model.objects)
        object->ensure_on_bed();
    const Points bed = get_bed_shape(config);
    if (copies == 1 && model.objects.size() == 1) {
        model.center_instances_around_point(unscale(BoundingBox(bed).center()));
        return;
    }
    if (copies > 1)
        duplicate_objects(model, size_t(copies));
    ArrangeParams rules;
    rules.min_obj_distance = scaled(6.);
    rules.progressind = [](unsigned, std::string) {};
    arrange_objects(model, bed, rules);
}

// Every move as ten little-endian floats: x y z, bead width and height, speed in mm/s, seconds, kind of move, feature, layer.
static void write_moves(const GCodeProcessorResult &result, const std::string &path)
{
    std::vector<float> rows;
    rows.reserve(result.moves.size() * 10);
    for (const auto &m : result.moves)
        rows.insert(rows.end(), {m.position.x(), m.position.y(), m.position.z(), m.width, m.height, m.actual_feedrate > 0 ? m.actual_feedrate : m.feedrate,
                                 m.time[0], float(m.type), float(m.extrusion_role), float(m.layer_id)});
    boost::nowide::ofstream file(path, std::ios::binary);
    file.write(reinterpret_cast<const char *>(rows.data()), std::streamsize(rows.size() * sizeof(float)));
    if (!file)
        throw RuntimeError("Could not write " + path);
}

int main(int argc, char **argv)
{
    boost::nowide::args utf8(argc, argv);
    std::map<std::string, std::string> given;
    std::vector<std::string> parts;
    std::vector<std::pair<std::string, double>> zones; // file, percent
    for (int i = 1; i < argc; ++i) {
        const std::string word = argv[i];
        if (word == "--zone" && i + 3 < argc && std::string(argv[i + 2]) == "--zone-infill") {
            zones.emplace_back(argv[i + 1], std::stod(argv[i + 3]));
            i += 3;
            continue;
        }
        if (word.rfind("--", 0) == 0 && i + 1 < argc)
            given[word.substr(2)] = argv[++i];
        else
            parts.push_back(word);
    }
    if (given.count("version") || (argc == 2 && std::string(argv[1]) == "--version")) {
        boost::nowide::cout << "ovslice, OrcaSlicer engine " << SoftFever_VERSION << std::endl;
        return 0;
    }
    if (parts.empty() || !given.count("machine") || !given.count("process") || !given.count("filament") || !given.count("out")) {
        boost::nowide::cerr << "ovslice --machine m.json --process p.json --filament f.json --out part.gcode [--statistics s.json] [--moves m.bin] [--copies n] [--zone z.stl --zone-infill 30] part.stl ..." << std::endl;
        return 2;
    }

    nlohmann::json answer = {{"engine", std::string("OrcaSlicer ") + SoftFever_VERSION}, {"warnings", nlohmann::json::array()}};
    const auto say = [&answer](int code) { boost::nowide::cout << answer.dump() << std::endl; return code; };
    try {
        set_logging_level(1);
        set_resources_dir((boost::filesystem::path(boost::dll::program_location().parent_path().string()) / "resources").string());
        set_temporary_dir(boost::filesystem::absolute(given["out"]).parent_path().string());

        const int copies = given.count("copies") ? std::max(1, std::stoi(given["copies"])) : 1;
        DynamicPrintConfig config = settings(given["machine"], given["process"], given["filament"]);
        Model model;
        for (const std::string &part : parts)
            for (const ModelObject *object : Model::read_from_file(part).objects)
                model.add_object(*object);
        for (const auto &[file, percent] : zones) {
            const Model zone = Model::read_from_file(file);
            for (ModelObject *object : model.objects)
                for (const ModelVolume *body : zone.objects.at(0)->volumes) {
                    TriangleMesh mesh = body->mesh();
                    mesh.transform(body->get_matrix());
                    ModelVolume *own = object->add_volume(std::move(mesh), ModelVolumeType::PARAMETER_MODIFIER);
                    own->config.set_key_value("sparse_infill_density", new ConfigOptionPercent(percent));
                }
            answer["zone"] = true;
            answer["zones"] = zones.size();
        }
        place(model, config, copies);

        Print print;
        std::mutex lock;
        print.set_status_callback([&](const PrintBase::SlicingStatus &status) {
            std::lock_guard<std::mutex> hold(lock);
            if (status.warning_step != -1 && !status.text.empty())
                answer["warnings"].push_back(status.text);
            else if (status.percent >= 0)
                boost::nowide::cerr << status.percent << " " << status.text << std::endl;
        });
        print.apply(model, config);
        print.is_BBL_printer() = config.opt_string("printer_model", true).rfind("Bambu Lab", 0) == 0;
        std::vector<StringObjectException> notes;
        if (const auto wrong = print.validate(&notes); !wrong.string.empty())
            throw RuntimeError(wrong.string);
        for (const auto &note : notes)
            answer["warnings"].push_back(note.string);

        Model::setExtruderParams(config, 1);
        Model::setPrintSpeedTable(config, print.config());
        print.process();
        if (const std::string conflict = print.get_conflict_string(); !conflict.empty())
            throw RuntimeError(conflict);
        GCodeProcessorResult result;
        print.export_gcode(given["out"], &result, nullptr);
        if (result.gcode_check_result.error_code)
            throw RuntimeError("The toolpath leaves the printable area of this printer");
        if (given.count("statistics"))
            export_gcode_statistics(result, given["statistics"]);
        if (given.count("moves")) {
            write_moves(result, given["moves"]);
            for (int role = 0; role < int(erCount); ++role)
                answer["features"].push_back(ExtrusionEntity::role_to_string(ExtrusionRole(role)));
        }
        answer["ok"] = true;
        return say(0);
    } catch (const std::exception &problem) {
        answer["ok"] = false;
        answer["error"] = problem.what();
        return say(1);
    }
}
