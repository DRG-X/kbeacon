#include <rclcpp/rclcpp.hpp>
#include <tf2_ros/buffer.h>
#include <tf2_ros/static_transform_broadcaster.h>
#include <tf2_ros/transform_broadcaster.h>
#include <tf2_ros/transform_listener.h>

void read_frame(rclcpp::Node::SharedPtr node) {
  tf2_ros::Buffer buffer(node->get_clock());
  tf2_ros::TransformListener listener(buffer);
  tf2_ros::TransformBroadcaster sender(node);
  tf2_ros::StaticTransformBroadcaster fixed_sender(node);
  auto transform = buffer.lookupTransform("odom", "base_link", tf2::TimePointZero);
}
