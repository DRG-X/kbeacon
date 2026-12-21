cmake_minimum_required(VERSION 3.16)
project(roslens_fixture_graph_001)

find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(std_msgs REQUIRED)

add_executable(fault fault.cpp)
target_compile_features(fault PRIVATE cxx_std_17)
target_link_libraries(fault PRIVATE rclcpp::rclcpp std_msgs::std_msgs__rosidl_typesupport_cpp)

install(TARGETS fault DESTINATION lib/${PROJECT_NAME})
ament_package()
