#include <chrono>
#include <functional>
#include <memory>
#include <thread>

#include "rclcpp/rclcpp.hpp"
#include "std_msgs/msg/string.hpp"
#include "std_srvs/srv/trigger.hpp"

using namespace std::chrono_literals;

class Faulty : public rclcpp::Node
{
public:
  Faulty() : rclcpp::Node("faulty_cpp")
  {
    calls_ = this->create_callback_group(rclcpp::CallbackGroupType::MutuallyExclusive);
    readers_ = this->create_callback_group(rclcpp::CallbackGroupType::Reentrant);
    client_ = this->create_client<std_srvs::srv::Trigger>("trigger", rclcpp::ServicesQoS(), calls_);
    timer_ = this->create_wall_timer(100ms, std::bind(&Faulty::tick, this), calls_);
    reader_ = this->create_wall_timer(100ms, [this]() {
      RCLCPP_INFO(this->get_logger(), "%d", this->count_);
    }, readers_);
  }

private:
  void tick()
  {
    ++this->count_;
    while (!client_->wait_for_service(100ms)) {
      std::this_thread::sleep_for(100ms);
    }
    auto future = client_->async_send_request(std::make_shared<std_srvs::srv::Trigger::Request>());
    future.wait();
    this->create_publisher<std_msgs::msg::String>("ephemeral", 10);
  }

  int count_{0};
  rclcpp::CallbackGroup::SharedPtr calls_;
  rclcpp::CallbackGroup::SharedPtr readers_;
  rclcpp::Client<std_srvs::srv::Trigger>::SharedPtr client_;
  rclcpp::TimerBase::SharedPtr timer_;
  rclcpp::TimerBase::SharedPtr reader_;
};

int main(int argc, char ** argv)
{
  rclcpp::init(argc, argv);
  auto node = std::make_shared<Faulty>();
  rclcpp::executors::MultiThreadedExecutor executor(rclcpp::ExecutorOptions(), 2);
  executor.add_node(node);
  executor.spin();
  rclcpp::shutdown();
}
