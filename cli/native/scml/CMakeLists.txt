cmake_minimum_required(VERSION 3.20)
project(dst_toolbox_scml LANGUAGES CXX)
set(klei "${CMAKE_CURRENT_SOURCE_DIR}/upstream/src/app/scml")
# Keep the pinned checkout byte-identical. Exclude the original driver at configure time.
file(READ "${klei}/main.cpp" source)
string(FIND "${source}" "int main( int argument_count, char** arguments )" boundary)
if(boundary LESS 1)
    message(FATAL_ERROR "Unknown Klei entry point")
endif()
string(SUBSTRING "${source}" 0 ${boundary} sampler)
file(WRITE "${CMAKE_CURRENT_BINARY_DIR}/sampler.inc" "${sampler}")
# Apply the same sampling and bounding box fixes to every build.
foreach(fix sampler bbox-control)
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/${fix}.patch")
    execute_process(COMMAND /usr/bin/patch -s -f -F 0 sampler.inc
        INPUT_FILE "${CMAKE_CURRENT_SOURCE_DIR}/${fix}.patch"
        WORKING_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}" COMMAND_ERROR_IS_FATAL ANY)
endforeach()
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${klei}/main.cpp")
add_executable(klei-scml-stage stage.cpp
    ${klei}/SCMLpp.cpp ${klei}/XML_Helpers.cpp
    ${klei}/tinyxml.cpp ${klei}/tinyxmlerror.cpp ${klei}/tinyxmlparser.cpp ${klei}/tinystr.cpp)
target_compile_features(klei-scml-stage PRIVATE cxx_std_17)
target_include_directories(klei-scml-stage PRIVATE
    "${CMAKE_CURRENT_BINARY_DIR}" "${klei}" "${klei}/../../lib")
