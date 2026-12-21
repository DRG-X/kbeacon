cmake_minimum_required(VERSION 3.16)
project(verify_scaffold_interfaces LANGUAGES CXX)

find_package(scaffold_interfaces REQUIRED)

add_executable(verify_interfaces verify.cpp)
target_compile_features(verify_interfaces PRIVATE cxx_std_17)
target_compile_options(verify_interfaces PRIVATE -Wall -Wextra -Wpedantic -Werror)
target_link_libraries(verify_interfaces PRIVATE
  scaffold_interfaces::scaffold_interfaces__rosidl_typesupport_cpp
)
