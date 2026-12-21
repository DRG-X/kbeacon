#include <chrono>
#include <memory>

#include "geometry_msgs/msg/pose_stamped.hpp"
#include "rclcpp/rclcpp.hpp"
#include "rclcpp_lifecycle/lifecycle_node.hpp"
#include "sensor_msgs/msg/image.hpp"
#include "std_msgs/msg/string.hpp"
#include "tf2_msgs/msg/tf_message.hpp"

int main(int argc, char **argv) {
  using namespace std::chrono_literals;
  rclcpp::init(argc, argv);
  auto node = std::make_shared<rclcpp::Node>("live_fixture");
  auto lifecycle = std::make_shared<rclcpp_lifecycle::LifecycleNode>("fixture_lifecycle");
  node->declare_parameter("gain", 1.25);
  node->declare_parameter("fixture_token", "synthetic-fixture-value");
  auto unmatched = node->create_subscription<std_msgs::msg::String>(
      "/fixture_unpublished", 10, [](std_msgs::msg::String::ConstSharedPtr) {});
  auto poses = node->create_publisher<geometry_msgs::msg::PoseStamped>("/fixture_pose", 10);
  auto images = node->create_publisher<sensor_msgs::msg::Image>("/fixture_image", rclcpp::SensorDataQoS());
  auto live_tf = node->create_publisher<tf2_msgs::msg::TFMessage>("/tf", 10);
  auto static_tf = node->create_publisher<tf2_msgs::msg::TFMessage>(
      "/tf_static", rclcpp::QoS(1).reliable().transient_local());

  tf2_msgs::msg::TFMessage static_message;
  auto &fixed = static_message.transforms.emplace_back();
  fixed.header.frame_id = "fixture_base";
  fixed.child_frame_id = "fixture_camera";
  fixed.transform.translation.z = 2.0;
  fixed.transform.rotation.w = 1.0;
  static_tf->publish(static_message);

  auto clock = node->get_clock();
  auto tick = node->create_wall_timer(50ms, [clock, poses, live_tf, images]() {
    auto stamp = clock->now();
    geometry_msgs::msg::PoseStamped pose;
    pose.header.stamp = stamp;
    pose.header.frame_id = "fixture_base";
    pose.pose.position.x = 1.25;
    pose.pose.orientation.w = 1.0;
    poses->publish(pose);

    tf2_msgs::msg::TFMessage dynamic;
    auto &transform = dynamic.transforms.emplace_back();
    transform.header.stamp = stamp;
    transform.header.frame_id = "fixture_odom";
    transform.child_frame_id = "fixture_base";
    transform.transform.translation.x = 1.25;
    transform.transform.rotation.w = 1.0;
    auto &stale = dynamic.transforms.emplace_back();
    stale.header.stamp = stamp - rclcpp::Duration(3, 0);
    stale.header.frame_id = "fixture_base";
    stale.child_frame_id = "fixture_stale";
    stale.transform.rotation.w = 1.0;
    live_tf->publish(dynamic);

    sensor_msgs::msg::Image image;
    image.header = pose.header;
    image.width = 1024;
    image.height = 128;
    image.step = 1024;
    image.encoding = "mono8";
    image.data.resize(131072);
    images->publish(image);
  });
  auto logger = node->get_logger();
  auto log = node->create_wall_timer(1s, [logger]() {
    RCLCPP_WARN(logger, "isolated fixture log");
  });
  rclcpp::executors::SingleThreadedExecutor executor;
  executor.add_node(node);
  executor.add_node(lifecycle->get_node_base_interface());
  executor.spin();
  rclcpp::shutdown();
}
