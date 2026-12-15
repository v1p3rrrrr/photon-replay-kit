#include "StillReader.hpp"
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

int main(int argc, char** argv) try {
    if (argc != 3) {
        std::cerr << "Usage: craw_unpack <input.craw> <output_dir>\n";
        return 2;
    }
    const std::filesystem::path outDir(argv[2]);
    std::filesystem::create_directories(outDir);

    std::ofstream index(outDir / "index.txt", std::ios::binary);
    index.exceptions(std::ios::badbit | std::ios::failbit);

    int frameIdx = 0;
    photon::crawstill::read(
        argv[1],
        [&](const std::string& meta) {
            std::ofstream mout(outDir / "meta.json", std::ios::binary);
            mout.exceptions(std::ios::badbit | std::ios::failbit);
            mout.write(meta.data(), static_cast<std::streamsize>(meta.size()));
        },
        [&](const std::string& frameMeta, photon::crawstill::Frame&& frame) {
            char stem[16];
            std::snprintf(stem, sizeof(stem), "f%02d", frameIdx++);
            const std::string rawName = std::string(stem) + ".u16";
            const std::string metaName = std::string(stem) + ".json";

            std::ofstream rout(outDir / rawName, std::ios::binary);
            rout.exceptions(std::ios::badbit | std::ios::failbit);
            rout.write(reinterpret_cast<const char*>(frame.pixels.data()),
                       static_cast<std::streamsize>(frame.pixels.size() * sizeof(uint16_t)));

            std::ofstream fmout(outDir / metaName, std::ios::binary);
            fmout.exceptions(std::ios::badbit | std::ios::failbit);
            fmout.write(frameMeta.data(), static_cast<std::streamsize>(frameMeta.size()));

            index << rawName << ' ' << metaName << ' ' << frame.width << ' '
                  << frame.height << ' ' << frame.cfa << '\n';
        });

    if (frameIdx == 0) {
        throw std::runtime_error("CRAW archive contains zero frames");
    }
    std::cout << "Unpacked " << frameIdx << " CRAW frames\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}