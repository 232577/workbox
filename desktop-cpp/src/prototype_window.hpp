#pragma once

#include "delivery_queue.hpp"
#include <filesystem>
#include <memory>

class QWidget;

namespace workbox::prototype {

std::unique_ptr<QWidget> createPrototypeWindow(const std::filesystem::path& source);

// Only the isolated acceptance harness supplies a storage backend.
std::unique_ptr<QWidget> createDeliveryTrialWindow(const std::filesystem::path& source, DeliveryQueue::Archive archive);

}  // namespace workbox::prototype
