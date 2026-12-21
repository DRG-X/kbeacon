#include <cstdlib>

#include "rclcpp/rclcpp.hpp"

int main(int argc, char **argv)
{
  rclcpp::init(argc, argv);
  const auto node = rclcpp::Node::make_shared("cmake_launch_fixture");
  // Keep the node discoverable while the workspace fixture captures the graph.
  if (std::getenv("ROSLENS_WORKSPACE_JOIN_FIXTURE") != nullptr) {
    rclcpp::spin(node);
  }
  rclcpp::shutdown();
  return 0;
}
