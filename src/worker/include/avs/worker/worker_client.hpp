#pragma once

#include "avs/core/ndjson_v2.hpp"
#include <chrono>
#include <filesystem>
#include <functional>
#include <memory>
#include <string>

namespace avs::worker {

using WorkerProgressCallback = std::function<void(const avs::core::ProgressEnvelope&)>;

class WorkerClient {
public:
    explicit WorkerClient(std::filesystem::path worker_executable_path);
    ~WorkerClient();

    WorkerClient(const WorkerClient&) = delete;
    WorkerClient& operator=(const WorkerClient&) = delete;

    WorkerClient(WorkerClient&&) noexcept;
    WorkerClient& operator=(WorkerClient&&) noexcept;

    bool start();
    void stop();
    [[nodiscard]] bool is_running() const noexcept;

    // Sends a method request, reads progress lines, and returns response result_json
    [[nodiscard]] std::string call_method(
        const std::string& method,
        const std::string& params_json,
        WorkerProgressCallback progress_cb = nullptr,
        std::chrono::milliseconds timeout = std::chrono::milliseconds(30000));

private:
    std::filesystem::path worker_path_;
    uint64_t next_request_id_{1};
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace avs::worker

