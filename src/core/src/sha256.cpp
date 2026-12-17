#include "avs/core/sha256.hpp"
#include <array>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>
#include <vector>

#if defined(_WIN32)
    #ifndef WIN32_LEAN_AND_MEAN
        #define WIN32_LEAN_AND_MEAN
    #endif
    #include <windows.h>
    #include <bcrypt.h>
#elif defined(__APPLE__)
    #include <CommonCrypto/CommonDigest.h>
#endif

namespace avs::core {

namespace {

std::string bytes_to_hex(const uint8_t* bytes, size_t length) {
    std::ostringstream oss;
    for (size_t i = 0; i < length; ++i) {
        oss << std::hex << std::setw(2) << std::setfill('0') << static_cast<int>(bytes[i]);
    }
    return oss.str();
}

#if defined(_WIN32)

class BCryptHasher {
public:
    BCryptHasher() {
        NTSTATUS status = BCryptOpenAlgorithmProvider(
            &alg_handle_,
            BCRYPT_SHA256_ALGORITHM,
            nullptr,
            0
        );
        if (!BCRYPT_SUCCESS(status)) {
            throw std::runtime_error("BCryptOpenAlgorithmProvider failed for SHA-256");
        }

        DWORD object_length = 0;
        DWORD data_len = 0;
        status = BCryptGetProperty(
            alg_handle_,
            BCRYPT_OBJECT_LENGTH,
            reinterpret_cast<PUCHAR>(&object_length),
            sizeof(DWORD),
            &data_len,
            0
        );
        if (!BCRYPT_SUCCESS(status)) {
            BCryptCloseAlgorithmProvider(alg_handle_, 0);
            throw std::runtime_error("BCryptGetProperty failed for object length");
        }

        hash_object_.resize(object_length);
        status = BCryptCreateHash(
            alg_handle_,
            &hash_handle_,
            hash_object_.data(),
            object_length,
            nullptr,
            0,
            0
        );
        if (!BCRYPT_SUCCESS(status)) {
            BCryptCloseAlgorithmProvider(alg_handle_, 0);
            throw std::runtime_error("BCryptCreateHash failed");
        }
    }

    ~BCryptHasher() {
        if (hash_handle_) {
            BCryptDestroyHash(hash_handle_);
        }
        if (alg_handle_) {
            BCryptCloseAlgorithmProvider(alg_handle_, 0);
        }
    }

    void update(const uint8_t* data, size_t size) {
        if (size == 0) return;
        NTSTATUS status = BCryptHashData(
            hash_handle_,
            const_cast<PUCHAR>(data),
            static_cast<ULONG>(size),
            0
        );
        if (!BCRYPT_SUCCESS(status)) {
            throw std::runtime_error("BCryptHashData failed");
        }
    }

    std::string finish() {
        std::array<uint8_t, 32> digest{};
        NTSTATUS status = BCryptFinishHash(
            hash_handle_,
            digest.data(),
            static_cast<ULONG>(digest.size()),
            0
        );
        if (!BCRYPT_SUCCESS(status)) {
            throw std::runtime_error("BCryptFinishHash failed");
        }
        return bytes_to_hex(digest.data(), digest.size());
    }

private:
    BCRYPT_ALG_HANDLE alg_handle_{nullptr};
    BCRYPT_HASH_HANDLE hash_handle_{nullptr};
    std::vector<uint8_t> hash_object_;
};

#elif defined(__APPLE__)

class AppleHasher {
public:
    AppleHasher() {
        CC_SHA256_Init(&ctx_);
    }

    void update(const uint8_t* data, size_t size) {
        if (size == 0) return;
        CC_SHA256_Update(&ctx_, data, static_cast<CC_LONG>(size));
    }

    std::string finish() {
        std::array<uint8_t, CC_SHA256_DIGEST_LENGTH> digest{};
        CC_SHA256_Final(digest.data(), &ctx_);
        return bytes_to_hex(digest.data(), digest.size());
    }

private:
    CC_SHA256_CTX ctx_{};
};

#endif

} // namespace

std::string compute_sha256(std::span<const uint8_t> data) {
#if defined(_WIN32)
    BCryptHasher hasher;
    hasher.update(data.data(), data.size());
    return hasher.finish();
#elif defined(__APPLE__)
    AppleHasher hasher;
    hasher.update(data.data(), data.size());
    return hasher.finish();
#else
    #error "Unsupported platform for native SHA-256"
#endif
}

std::string compute_sha256(std::string_view data) {
    return compute_sha256(std::span<const uint8_t>(
        reinterpret_cast<const uint8_t*>(data.data()),
        data.size()
    ));
}

std::string compute_sha256_file(const std::filesystem::path& file_path) {
    std::ifstream stream(file_path, std::ios::binary);
    if (!stream.is_open()) {
        throw std::runtime_error("Failed to open file for SHA-256 computation: " + file_path.string());
    }

#if defined(_WIN32)
    BCryptHasher hasher;
#elif defined(__APPLE__)
    AppleHasher hasher;
#endif

    std::array<uint8_t, 65536> buffer{};
    while (stream.read(reinterpret_cast<char*>(buffer.data()), buffer.size()) || stream.gcount() > 0) {
        hasher.update(buffer.data(), static_cast<size_t>(stream.gcount()));
    }

    return hasher.finish();
}

} // namespace avs::core

