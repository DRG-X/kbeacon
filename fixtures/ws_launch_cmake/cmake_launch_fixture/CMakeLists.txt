cmake_minimum_required(VERSION 3.22)
project(cmake_launch_fixture)

find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)

add_executable(available src/main.cpp)
add_executable(missing src/main.cpp)
ament_target_dependencies(available rclcpp)
ament_target_dependencies(missing rclcpp)
install(TARGETS available RUNTIME DESTINATION lib/${PROJECT_NAME})
install(PROGRAMS scripts/smoke DESTINATION lib/cmake_launch_fixture)
install(DIRECTORY launch DESTINATION share/${PROJECT_NAME})

ament_package()
