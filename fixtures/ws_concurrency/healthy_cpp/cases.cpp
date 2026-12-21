#include <chrono>
#include <functional>
#include <memory>
#include <mutex>

#include "rclcpp/rclcpp.hpp"
#include "std_msgs/msg/string.hpp"
#include "std_srvs/srv/trigger.hpp"

using namespace std::chrono_literals;

class Healthy : public rclcpp::Node
{
public:
  Healthy() : rclcpp::Node("healthy_cpp")
  {
    calls_ = this->create_callback_group(rclcpp::CallbackGroupType::MutuallyExclusive);
    readers_ = this->create_callback_group(rclcpp::CallbackGroupType::Reentrant);
    client_ = this->create_client<std_srvs::srv::Trigger>("trigger", rclcpp::ServicesQoS(), calls_);
    publisher_ = this->create_publisher<std_msgs::msg::String>("output", 10);
    timer_ = this->create_wall_timer(100ms, std::bind(&Healthy::tick, this), calls_);
    reader_ = this->create_wall_timer(100ms, [this]() {
      std::lock_guard<std::mutex> guard(mutex_);
      std_msgs::msg::String message;
      message.data = std::to_string(this->count_);
      publisher_->publish(message);
    }, readers_);
  }

private:
  void tick()
  {
    std::lock_guard<std::mutex> guard(mutex_);
    ++this->count_;
    if (client_->service_is_ready()) {
      client_->async_send_request(std::make_shared<std_srvs::srv::Trigger::Request>());
    }
  }

  int count_{0};
  std::mutex mutex_;
  rclcpp::CallbackGroup::SharedPtr calls_;
  rclcpp::CallbackGroup::SharedPtr readers_;
  rclcpp::Client<std_srvs::srv::Trigger>::SharedPtr client_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr publisher_;
  rclcpp::TimerBase::SharedPtr timer_;
  rclcpp::TimerBase::SharedPtr reader_;
};

int main(int argc, char ** argv)
{
  rclcpp::init(argc, argv);
  auto node = std::make_shared<Healthy>();
  rclcpp::executors::MultiThreadedExecutor executor(rclcpp::ExecutorOptions(), 2);
  executor.add_node(node);
  executor.spin();
  rclcpp::shutdown();
}
