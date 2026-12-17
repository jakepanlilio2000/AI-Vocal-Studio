#pragma once

#include <cstdint>
#include <stdexcept>
#include <string>
#include <compare>

namespace avs::core {

class TimeSpan {
public:
    constexpr TimeSpan() noexcept : microseconds_(0) {}
    constexpr explicit TimeSpan(int64_t microseconds) noexcept : microseconds_(microseconds) {}

    static constexpr TimeSpan from_microseconds(int64_t us) noexcept {
        return TimeSpan(us);
    }

    static constexpr TimeSpan from_milliseconds(double ms) noexcept {
        return TimeSpan(static_cast<int64_t>(ms * 1000.0));
    }

    static constexpr TimeSpan from_seconds(double s) noexcept {
        return TimeSpan(static_cast<int64_t>(s * 1000000.0));
    }

    [[nodiscard]] constexpr int64_t microseconds() const noexcept { return microseconds_; }
    [[nodiscard]] constexpr double milliseconds() const noexcept { return static_cast<double>(microseconds_) / 1000.0; }
    [[nodiscard]] constexpr double seconds() const noexcept { return static_cast<double>(microseconds_) / 1000000.0; }

    constexpr TimeSpan operator+(const TimeSpan& other) const noexcept {
        return TimeSpan(microseconds_ + other.microseconds_);
    }

    constexpr TimeSpan operator-(const TimeSpan& other) const noexcept {
        return TimeSpan(microseconds_ - other.microseconds_);
    }

    constexpr TimeSpan operator*(int64_t scalar) const noexcept {
        return TimeSpan(microseconds_ * scalar);
    }

    constexpr TimeSpan operator/(int64_t scalar) const {
        if (scalar == 0) throw std::invalid_argument("Division by zero in TimeSpan");
        return TimeSpan(microseconds_ / scalar);
    }

    constexpr auto operator<=>(const TimeSpan& other) const noexcept = default;

private:
    int64_t microseconds_;
};

class TimeInterval {
public:
    constexpr TimeInterval() noexcept : start_(0), end_(0) {}

    constexpr TimeInterval(TimeSpan start, TimeSpan end) : start_(start), end_(end) {
        if (start >= end) {
            throw std::invalid_argument("Invalid TimeInterval: start must be strictly less than end [start_us, end_us)");
        }
    }

    [[nodiscard]] constexpr TimeSpan start() const noexcept { return start_; }
    [[nodiscard]] constexpr TimeSpan end() const noexcept { return end_; }
    [[nodiscard]] constexpr TimeSpan duration() const noexcept { return end_ - start_; }

    [[nodiscard]] constexpr bool contains(TimeSpan time) const noexcept {
        return time >= start_ && time < end_;
    }

    [[nodiscard]] constexpr bool intersects(const TimeInterval& other) const noexcept {
        return start_ < other.end_ && end_ > other.start_;
    }

    constexpr auto operator<=>(const TimeInterval& other) const noexcept = default;

private:
    TimeSpan start_;
    TimeSpan end_;
};

} // namespace avs::core

