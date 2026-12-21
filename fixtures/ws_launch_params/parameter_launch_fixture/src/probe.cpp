#include <cstdlib>

#include "rclcpp/rclcpp.hpp"

int main(int argc, char ** argv)
{
  rclcpp::init(argc, argv);
  const auto node = rclcpp::Node::make_shared("parameter_launch_fixture");
  const auto pulse_ms = node->declare_parameter("pulse_ms", 100);
  RCLCPP_INFO_STREAM(node->get_logger(), "pulse_ms=" << pulse_ms);
  // Keep the node discoverable while the workspace fixture captures the graph.
  if (std::getenv("ROSLENS_WORKSPACE_JOIN_FIXTURE") != nullptr) {
    rclcpp::spin(node);
  }
  rclcpp::shutdown();
  return 0;
}
