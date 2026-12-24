// M5 wrapper checks bone topology and key coverage before invoking this private stage.
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <sstream>
#include <cctype>
#include <cstdio>
#ifdef __linux__
#include <fcntl.h>
#endif
#include "sampler.inc"

namespace fs = std::filesystem;
using Node = TiXmlElement;

static void require(bool ok, const string& reason) {
    if (!ok) throw runtime_error(reason);
}

static int number(Node* node, const char* attr) {
    int value = -1;
    require(node->QueryIntAttribute(attr, &value) == TIXML_SUCCESS && value >= 0,
            string("invalid_integer ") + node->Value() + "." + attr);
    return value;
}

static string checked_name(const string& name) {
    require(!name.empty() && name.size() < MAX_NAME_LENGTH &&
            name.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_./- ") == string::npos,
            "unsupported_name " + name.substr(0, 48));
    return name;
}

static string name_of(Node* node) {
    const char* value = node->Attribute("name");
    return checked_name(value ? value : "");
}

static string folded(string s) {
    for (auto& c : s) c = char(tolower(static_cast<unsigned char>(c)));
    return s;
}

static void check_files(Node* root, const fs::path& base) {
    set<string> names, keys;
    int count = 0;
    for (Node* f = root->FirstChildElement("folder"); f; f = f->NextSiblingElement("folder")) {
        string symbol = name_of(f);
        require(names.insert(folded(skip_slash(symbol.c_str()))).second, "duplicate_symbol " + symbol);
        int index = 0;
        for (Node* img = f->FirstChildElement("file"); img; img = img->NextSiblingElement("file")) {
            require(++count <= 256 && number(img, "id") == index++, "unsupported_file_index " + symbol);
            fs::path path(name_of(img));
            require(path.is_relative() && path.extension() == ".png", "invalid_image_path " + path.string());
            require(keys.insert(folded(path.stem().string())).second, "duplicate_image_key " + path.string());
            fs::path target = base;
            for (const auto& part : path) {
                require(part != ".." && part != "." && !fs::is_symlink(target /= part),
                        "invalid_image_path " + path.string());
            }
            require(fs::is_regular_file(target), "missing_image " + path.string());
            for (auto dim : {"width", "height"}) {
                int value = number(img, dim);
                require(value > 0 && value <= 4096, "invalid_size " + path.string());
            }
        }
        require(index > 0, "empty_folder " + symbol);
    }
    require(count > 0, "missing_images");
}

// Reject ambiguous IDs before SCMLpp silently collapses duplicates in its maps.
static void check_ids(Node* parent, int depth = 0) {
    require(depth < 16, "xml_depth");
    set<pair<string, int>> seen;
    for (Node* n = parent->FirstChildElement(); n; n = n->NextSiblingElement()) {
        const string tag(n->Value());
        if (tag == "folder" || tag == "entity" || tag == "animation" || tag == "file" ||
            tag == "key" || tag == "timeline" || tag == "object_ref" || tag == "bone_ref") {
            require(seen.emplace(tag, number(n, "id")).second, "duplicate_id " + tag);
        }
        check_ids(n, depth + 1);
    }
}

static int check_animations(s_data& data) {
    int filtered = 0, entries = 0;
    size_t expanded = 0;
    for (auto& [eid, entity] : data.entities) {
        checked_name(entity->name);
        set<string> names;
        for (auto& [aid, a] : entity->animations) {
            const string label = checked_name(a->name);
            require(names.insert(folded(label)).second, "duplicate_animation " + label);
            require(++entries <= 64 && a->length > 0 && a->length <= 60000, "invalid_length " + label);
            require(!a->timelines.empty(), "empty_timeline " + label);
            expanded += a->timelines.size() * get_anim_frame_count(a->length);
            require(expanded <= 65536, "sample_limit " + label);
            for (auto& [tid, t] : a->timelines) {
                const string layer = label + "/" + checked_name(t->name);
                if (t->object_type == "bone") continue;
                require(t->object_type == "sprite", "unsupported_timeline " + layer);
                require(!t->keys.empty(), "empty_timeline " + layer);
                for (auto& [kid, key] : t->keys) {
                    const auto& obj = key->object;
                    require(key->has_object && data.folders.count(obj.folder) &&
                            data.folders.at(obj.folder)->files.count(obj.file),
                            "bad_image_ref " + layer + " key=" + to_string(kid));
                }
            }
            require(!a->mainline.keys.empty(), "empty_mainline " + label);
            for (auto& [kid, key] : a->mainline.keys) {
                require(!key->objects.empty(), "unsupported_mainline " + label);
                for (auto& [oid, obj] : key->objects) {
                    auto* r = obj.object_ref;
                    require(r && a->timelines.count(r->timeline) &&
                            a->timelines.at(r->timeline)->keys.count(r->key),
                            "bad_mainline_ref " + label + " key=" + to_string(kid));
                }
            }
            if (!is_valid_animation(*a)) {
                cerr << "filtered " << label << " length_ms=" << a->length << '\n';
                ++filtered;
            } else if (a->length % (1000 / FRAME_RATE)) {
                cerr << "partial_tick " << label << " length_ms=" << a->length << '\n';
            }
        }
    }
    require(entries > 0, "missing_animation");
    return filtered;
}

// Both names live on one volume. Unlike filesystem::rename on POSIX,
// these primitives refuse an existing destination, including a dangling link.
static void publish_new(const fs::path& from, const fs::path& to) {
#ifdef _WIN32
    require(_wrename(from.c_str(), to.c_str()) == 0, "stage_publish_failed");
#elif defined(__APPLE__)
    require(renamex_np(from.c_str(), to.c_str(), RENAME_EXCL) == 0, "stage_publish_failed");
#elif defined(__linux__)
    require(renameat2(AT_FDCWD, from.c_str(), AT_FDCWD, to.c_str(), RENAME_NOREPLACE) == 0,
            "stage_publish_failed");
#else
#error "This platform needs an exclusive rename primitive"
#endif
}

static int convert(const fs::path& input, const fs::path& stage) {
    require(fs::is_regular_file(input) && fs::file_size(input) <= 1024 * 1024, "invalid_input");
    require(!fs::is_symlink(stage) && fs::is_directory(stage) && fs::is_empty(stage),
            "stage_must_be_empty");
    ifstream in(input, ios::binary);
    string xml((istreambuf_iterator<char>(in)), {});
    require(xml.find("<!DOCTYPE") == string::npos && xml.find("<!ENTITY") == string::npos &&
            xml.find('\0') == string::npos, "forbidden_xml");
    TiXmlDocument doc;
    doc.Parse(xml.c_str(), nullptr, TIXML_ENCODING_UTF8);
    auto* root = doc.RootElement();
    require(!doc.Error() && root && string(root->Value()) == "spriter_data", "invalid_scml");
    check_ids(root);
    check_files(root, input.parent_path());
    s_data data;
    data.name = checked_name(input.filename().string());
    require(data.load(root), "scml_load_failed");
    int filtered = check_animations(data);

    // A single invocation owns this private stage. Publish no files if all clips vanished.
    auto work = stage / ".sampling";
    const fs::path outputs[] = {stage / "build.xml", stage / "animation.xml", stage / "images.lst"};
    size_t published = 0;
    require(fs::create_directory(work), "stage_busy");
    // The caller runs this tool with its working directory at the stage. Keep
    // these paths relative: Windows filesystem::path is wide, while the pinned
    // sampler uses narrow C paths. ASCII relative paths work under Unicode
    // working directories without lossy path conversion.
    try {
        const string work_arg = work.string();
        char** paths = nullptr;
        int count = 0;
        build_scml(data, paths, count, work_arg.c_str());
        TiXmlDocument build, anim;
        require(build.LoadFile((work / "build.xml").string().c_str()) && build.FirstChildElement("Build"),
                "invalid_build_output");
        if (!fs::exists(work / "animation.xml")) {
            require(filtered > 0, "missing_animation_output");
            throw runtime_error("all_filtered animation.xml=absent");
        }
        require(anim.LoadFile((work / "animation.xml").string().c_str()) && anim.FirstChildElement("Anims") &&
                anim.RootElement()->FirstChildElement("anim"), "invalid_animation_output");
        ofstream list(work / "images.lst");
        for (int i = 0; i < count; ++i) list << paths[i] << '\n';
        list.close();
        require(list.good(), "image_list_failed");
        for (const auto& file : outputs) {
            publish_new(work / file.filename(), file);
            ++published;
        }
        fs::remove_all(work);
    } catch (...) {
        std::error_code ignored;
        while (published) fs::remove(outputs[--published], ignored);
        fs::remove_all(work, ignored);
        throw;
    }
    // A mixed clip is evidence only; the process must report the filtered input.
    return filtered ? 1 : 0;
}

int main(int argc, char** argv) {
    if (argc != 5 || string(argv[1]) != "--input" || string(argv[3]) != "--stage") {
        cerr << "usage: klei-scml-stage --input FILE.scml --stage EMPTY_DIR\n";
        return 2;
    }
    try {
        return convert(fs::path(argv[2]), fs::path(argv[4]));
    } catch (const exception& e) {
        cerr << "stage: " << e.what() << '\n';
        return 1;
    }
}
