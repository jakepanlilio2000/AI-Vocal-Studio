#pragma once

#include "avs/worker/worker_protocol.hpp"
#include <filesystem>
#include <functional>

namespace avs::worker {

class OnnxSeparator {
public:
    explicit OnnxSeparator(std::string provider = "cpu");

    [[nodiscard]] const std::string& provider() const noexcept { return provider_; }
    void set_provider(std::string provider) { provider_ = std::move(provider); }

    [[nodiscard]] SeparateResponse separate_2stem(
        const SeparateRequest& req,
        ProgressFn progress = nullptr);

    [[nodiscard]] SeparateResponse separate_4stem(
        const SeparateRequest& req,
        ProgressFn progress = nullptr);

private:
    std::string provider_;
};

} // namespace avs::worker

