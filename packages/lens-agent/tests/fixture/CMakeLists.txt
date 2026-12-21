cmake_minimum_required(VERSION 3.16)
project(roslens_live_fixture)

find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(rclcpp_lifecycle REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(std_msgs REQUIRED)
find_package(tf2_msgs REQUIRED)

add_executable(live_fixture live_fixture.cpp)
target_compile_features(live_fixture PRIVATE cxx_std_17)
target_link_libraries(live_fixture PRIVATE
  rclcpp::rclcpp
  rclcpp_lifecycle::rclcpp_lifecycle
  geometry_msgs::geometry_msgs__rosidl_typesupport_cpp
  sensor_msgs::sensor_msgs__rosidl_typesupport_cpp
  std_msgs::std_msgs__rosidl_typesupport_cpp
  tf2_msgs::tf2_msgs__rosidl_typesupport_cpp
)

install(TARGETS live_fixture DESTINATION lib/${PROJECT_NAME})
ament_package()
