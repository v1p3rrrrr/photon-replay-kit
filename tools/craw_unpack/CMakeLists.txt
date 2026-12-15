cmake_minimum_required(VERSION 3.22)
project(craw_unpack LANGUAGES CXX)

set(PHOTON_CPP "${CMAKE_CURRENT_SOURCE_DIR}/../../PhotonCamera/app/src/main/cpp" CACHE PATH "PhotonCamera cpp root")
include("${PHOTON_CPP}/cmake/Craw.cmake")

add_executable(craw_unpack craw_unpack.cpp)
target_compile_features(craw_unpack PRIVATE cxx_std_20)
target_link_libraries(craw_unpack PRIVATE photon_craw_still)