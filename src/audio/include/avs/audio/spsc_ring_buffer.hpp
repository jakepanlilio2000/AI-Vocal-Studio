#pragma once

#if defined(_MSC_VER)
#pragma warning(push)
#pragma warning(disable: 4324)
#endif

#include <atomic>
#include <cstddef>
#include <vector>

namespace avs::audio {

class SpscFloatRingBuffer {
public:
    explicit SpscFloatRingBuffer(size_t capacity)
        : capacity_(next_power_of_two(capacity))
        , mask_(capacity_ - 1)
        , buffer_(capacity_) {
    }

    size_t write(const float* data, size_t count) noexcept {
        const size_t write_pos = write_idx_.load(std::memory_order_relaxed);
        const size_t read_pos = read_idx_.load(std::memory_order_acquire);
        const size_t available = capacity_ - (write_pos - read_pos);
        const size_t to_write = (count < available) ? count : available;

        for (size_t i = 0; i < to_write; ++i) {
            buffer_[(write_pos + i) & mask_] = data[i];
        }

        write_idx_.store(write_pos + to_write, std::memory_order_release);
        return to_write;
    }

    size_t read(float* data, size_t count) noexcept {
        const size_t write_pos = write_idx_.load(std::memory_order_acquire);
        const size_t read_pos = read_idx_.load(std::memory_order_relaxed);
        const size_t available = write_pos - read_pos;
        const size_t to_read = (count < available) ? count : available;

        for (size_t i = 0; i < to_read; ++i) {
            data[i] = buffer_[(read_pos + i) & mask_];
        }

        read_idx_.store(read_pos + to_read, std::memory_order_release);
        return to_read;
    }

    [[nodiscard]] size_t available_read() const noexcept {
        const size_t write_pos = write_idx_.load(std::memory_order_acquire);
        const size_t read_pos = read_idx_.load(std::memory_order_relaxed);
        return write_pos - read_pos;
    }

    [[nodiscard]] size_t available_write() const noexcept {
        return capacity_ - available_read();
    }

    [[nodiscard]] size_t capacity() const noexcept {
        return capacity_;
    }

    void reset() noexcept {
        read_idx_.store(0, std::memory_order_relaxed);
        write_idx_.store(0, std::memory_order_relaxed);
    }

private:
    const size_t capacity_;
    const size_t mask_;
    std::vector<float> buffer_;
    alignas(64) std::atomic<size_t> write_idx_{0};
    alignas(64) std::atomic<size_t> read_idx_{0};

    static size_t next_power_of_two(size_t val) noexcept {
        size_t power = 1;
        while (power < val) {
            power <<= 1;
        }
        return (power < 1024) ? 1024 : power;
    }
};

#if defined(_MSC_VER)
#pragma warning(pop)
#endif

} // namespace avs::audio

