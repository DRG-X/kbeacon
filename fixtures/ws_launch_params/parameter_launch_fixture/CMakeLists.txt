cmake_minimum_required(VERSION 3.22)
project(parameter_launch_fixture)

find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)

add_executable(probe src/probe.cpp)
ament_target_dependencies(probe rclcpp)
install(TARGETS probe RUNTIME DESTINATION lib/${PROJECT_NAME})
install(DIRECTORY config launch DESTINATION share/${PROJECT_NAME})

ament_package()
