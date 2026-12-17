#include "avs/models/model_downloader.hpp"
#include "avs/models/model_manager.hpp"
#include "avs/core/atomic_file.hpp"
#include "avs/core/sha256.hpp"
#include "avs/pal/paths.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <thread>
#include <vector>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <winhttp.h>
#endif

namespace avs::models {

const char* to_string(DownloadState state) noexcept {
    switch (state) {
        case DownloadState::Idle: return "idle";
        case DownloadState::Connecting: return "connecting";
        case DownloadState::Downloading: return "downloading";
        case DownloadState::Verifying: return "verifying";
        case DownloadState::Completed: return "completed";
        case DownloadState::Failed: return "failed";
        case DownloadState::Cancelled: return "cancelled";
    }
    return "unknown";
}

namespace {

#ifdef _WIN32
struct WinHttpHandleDeleter {
    void operator()(HINTERNET h) const noexcept {
        if (h != NULL) {
            WinHttpCloseHandle(h);
        }
    }
};

using ScopedHInternet = std::unique_ptr<void, WinHttpHandleDeleter>;

struct ParsedUrl {
    bool is_https{false};
    std::wstring host;
    INTERNET_PORT port{INTERNET_DEFAULT_HTTP_PORT};
    std::wstring path;
};

ParsedUrl parse_url(const std::string& url_str) {
    ParsedUrl parsed;
    std::string rest = url_str;

    if (rest.rfind("https://", 0) == 0) {
        parsed.is_https = true;
        parsed.port = INTERNET_DEFAULT_HTTPS_PORT;
        rest = rest.substr(8);
    } else if (rest.rfind("http://", 0) == 0) {
        parsed.is_https = false;
        parsed.port = INTERNET_DEFAULT_HTTP_PORT;
        rest = rest.substr(7);
    } else {
        throw std::invalid_argument("URL must start with http:// or https://: " + url_str);
    }

    size_t slash_pos = rest.find('/');
    std::string host_str;
    std::string path_str;

    if (slash_pos == std::string::npos) {
        host_str = rest;
        path_str = "/";
    } else {
        host_str = rest.substr(0, slash_pos);
        path_str = rest.substr(slash_pos);
    }

    size_t colon_pos = host_str.find(':');
    if (colon_pos != std::string::npos) {
        parsed.port = static_cast<INTERNET_PORT>(std::stoul(host_str.substr(colon_pos + 1)));
        host_str = host_str.substr(0, colon_pos);
    }

    parsed.host = std::wstring(host_str.begin(), host_str.end());
    parsed.path = std::wstring(path_str.begin(), path_str.end());
    return parsed;
}
#endif

} // namespace

ModelDownloader::ModelDownloader(std::filesystem::path scratch_dir)
    : scratch_dir_(std::move(scratch_dir)) {
    if (scratch_dir_.empty()) {
        scratch_dir_ = avs::pal::get_scratch_dir();
    }
}

DownloadResult ModelDownloader::download(
    const ModelDescriptor& descriptor,
    const std::filesystem::path& destination_dir,
    ProgressCallback progress_cb,
    std::shared_ptr<CancellationToken> cancel_token) {

    if (descriptor.urls.empty()) {
        DownloadResult res;
        res.success = false;
        res.final_state = DownloadState::Failed;
        res.error_message = "No download URLs provided in descriptor for model: " + descriptor.model_id;
        return res;
    }

    DownloadResult last_result;
    for (const auto& url : descriptor.urls) {
        if (cancel_token && cancel_token->is_cancelled()) {
            last_result.success = false;
            last_result.final_state = DownloadState::Cancelled;
            last_result.error_message = "Download cancelled";
            return last_result;
        }

        last_result = download_from_url(url, descriptor, destination_dir, progress_cb, cancel_token);
        if (last_result.success) {
            return last_result;
        }
        if (last_result.final_state == DownloadState::Cancelled) {
            return last_result;
        }
    }

    return last_result;
}

DownloadResult ModelDownloader::download_from_url(
    const std::string& url,
    const ModelDescriptor& descriptor,
    const std::filesystem::path& destination_dir,
    ProgressCallback progress_cb,
    std::shared_ptr<CancellationToken> cancel_token) {

    DownloadResult result;
    result.success = false;
    result.final_state = DownloadState::Failed;

    std::filesystem::path scratch = scratch_dir_.empty() ? avs::pal::get_scratch_dir() : scratch_dir_;
    std::error_code ec;
    std::filesystem::create_directories(scratch, ec);
    std::filesystem::create_directories(destination_dir, ec);

    std::filesystem::path part_path = scratch / (descriptor.model_id + ".part");

    uint64_t resume_offset = 0;
    if (std::filesystem::exists(part_path, ec)) {
        uint64_t existing_size = std::filesystem::file_size(part_path, ec);
        if (existing_size > 0 && existing_size < descriptor.expected_bytes) {
            resume_offset = existing_size;
        } else if (existing_size == descriptor.expected_bytes) {
            std::string hash = avs::core::compute_sha256_file(part_path);
            std::string expected_hash = descriptor.sha256;
            std::transform(hash.begin(), hash.end(), hash.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
            std::transform(expected_hash.begin(), expected_hash.end(), expected_hash.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
            if (hash == expected_hash) {
                std::filesystem::path final_path = destination_dir / descriptor.filename;
                avs::core::atomic_publish_file(part_path, final_path);
                (void)ModelManager::write_verified_receipt(final_path, descriptor);
                result.success = true;
                result.final_state = DownloadState::Completed;
                result.final_path = final_path;
                result.bytes_downloaded = existing_size;
                if (progress_cb) {
                    DownloadProgress p;
                    p.bytes_received = existing_size;
                    p.total_bytes = descriptor.expected_bytes;
                    p.state = DownloadState::Completed;
                    progress_cb(p);
                }
                return result;
            } else {
                std::filesystem::remove(part_path, ec);
                resume_offset = 0;
            }
        } else {
            std::filesystem::remove(part_path, ec);
            resume_offset = 0;
        }
    }

#ifdef _WIN32
    if (progress_cb) {
        DownloadProgress p;
        p.bytes_received = resume_offset;
        p.total_bytes = descriptor.expected_bytes;
        p.state = DownloadState::Connecting;
        progress_cb(p);
    }

    ParsedUrl parsed;
    try {
        parsed = parse_url(url);
    } catch (const std::exception& ex) {
        result.error_message = ex.what();
        return result;
    }

    ScopedHInternet session(WinHttpOpen(L"AI-Vocal-Studio/1.0",
                                        WINHTTP_ACCESS_TYPE_DEFAULT_PROXY,
                                        WINHTTP_NO_PROXY_NAME,
                                        WINHTTP_NO_PROXY_BYPASS,
                                        0));
    if (!session) {
        result.error_message = "WinHttpOpen failed: " + std::to_string(GetLastError());
        return result;
    }

    ScopedHInternet connect(WinHttpConnect(session.get(),
                                           parsed.host.c_str(),
                                           parsed.port,
                                           0));
    if (!connect) {
        result.error_message = "WinHttpConnect failed: " + std::to_string(GetLastError());
        return result;
    }

    DWORD flags = parsed.is_https ? WINHTTP_FLAG_SECURE : 0;
    ScopedHInternet request(WinHttpOpenRequest(connect.get(),
                                              L"GET",
                                              parsed.path.c_str(),
                                              NULL,
                                              WINHTTP_NO_REFERER,
                                              WINHTTP_DEFAULT_ACCEPT_TYPES,
                                              flags));
    if (!request) {
        result.error_message = "WinHttpOpenRequest failed: " + std::to_string(GetLastError());
        return result;
    }

    DWORD redirect_policy = WINHTTP_OPTION_REDIRECT_POLICY_ALWAYS;
    WinHttpSetOption(request.get(), WINHTTP_OPTION_REDIRECT_POLICY, &redirect_policy, sizeof(redirect_policy));

    if (resume_offset > 0) {
        std::wstring range_header = L"Range: bytes=" + std::to_wstring(resume_offset) + L"-\r\n";
        WinHttpAddRequestHeaders(request.get(), range_header.c_str(), static_cast<DWORD>(-1), WINHTTP_ADDREQ_FLAG_ADD);
    }

    if (!WinHttpSendRequest(request.get(), WINHTTP_NO_ADDITIONAL_HEADERS, 0, WINHTTP_NO_REQUEST_DATA, 0, 0, 0)) {
        result.error_message = "WinHttpSendRequest failed: " + std::to_string(GetLastError());
        return result;
    }

    if (!WinHttpReceiveResponse(request.get(), NULL)) {
        result.error_message = "WinHttpReceiveResponse failed: " + std::to_string(GetLastError());
        return result;
    }

    DWORD status_code = 0;
    DWORD status_size = sizeof(status_code);
    if (!WinHttpQueryHeaders(request.get(),
                             WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                             WINHTTP_HEADER_NAME_BY_INDEX,
                             &status_code,
                             &status_size,
                             WINHTTP_NO_HEADER_INDEX)) {
        result.error_message = "WinHttpQueryHeaders failed: " + std::to_string(GetLastError());
        return result;
    }

    bool append_mode = false;
    if (status_code == 206) {
        append_mode = true;
    } else if (status_code == 200) {
        append_mode = false;
        resume_offset = 0;
    } else if (status_code == 416) {
        std::filesystem::remove(part_path, ec);
        if (resume_offset > 0) {
            return download_from_url(url, descriptor, destination_dir, progress_cb, cancel_token);
        }
        result.error_message = "HTTP request returned Range Not Satisfiable (416)";
        return result;
    } else {
        result.error_message = "HTTP request returned error status: " + std::to_string(status_code);
        return result;
    }

    std::ios_base::openmode openmode = std::ios::binary | std::ios::out;
    if (append_mode) {
        openmode |= std::ios::app;
    } else {
        openmode |= std::ios::trunc;
    }

    std::ofstream out_file(part_path, openmode);
    if (!out_file.is_open()) {
        result.error_message = "Failed to open part file for writing: " + part_path.string();
        return result;
    }

    uint64_t current_bytes = resume_offset;
    auto last_progress_time = std::chrono::steady_clock::now();
    uint64_t bytes_since_last_progress = 0;
    std::vector<char> buffer(64 * 1024);
    bool stream_ok = true;

    while (true) {
        if (cancel_token && cancel_token->is_cancelled()) {
            result.final_state = DownloadState::Cancelled;
            result.error_message = "Download cancelled by user";
            stream_ok = false;
            break;
        }

        DWORD bytes_avail = 0;
        if (!WinHttpQueryDataAvailable(request.get(), &bytes_avail)) {
            result.error_message = "WinHttpQueryDataAvailable failed: " + std::to_string(GetLastError());
            stream_ok = false;
            break;
        }

        if (bytes_avail == 0) {
            break;
        }

        DWORD to_read = (bytes_avail < static_cast<DWORD>(buffer.size())) ? bytes_avail : static_cast<DWORD>(buffer.size());
        DWORD bytes_read = 0;
        if (!WinHttpReadData(request.get(), buffer.data(), to_read, &bytes_read)) {
            result.error_message = "WinHttpReadData failed: " + std::to_string(GetLastError());
            stream_ok = false;
            break;
        }

        if (bytes_read == 0) {
            break;
        }

        out_file.write(buffer.data(), bytes_read);
        current_bytes += bytes_read;
        bytes_since_last_progress += bytes_read;

        auto now = std::chrono::steady_clock::now();
        auto elapsed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(now - last_progress_time).count();
        if (progress_cb && elapsed_ms >= 100) {
            double speed = (elapsed_ms > 0) ? (static_cast<double>(bytes_since_last_progress) * 1000.0 / static_cast<double>(elapsed_ms)) : 0.0;
            DownloadProgress p;
            p.bytes_received = current_bytes;
            p.total_bytes = descriptor.expected_bytes;
            p.speed_bytes_per_sec = speed;
            p.state = DownloadState::Downloading;
            progress_cb(p);
            last_progress_time = now;
            bytes_since_last_progress = 0;
        }
    }
    out_file.close();

    if (!stream_ok) {
        return result;
    }

    uint64_t final_part_size = std::filesystem::file_size(part_path, ec);
    if (final_part_size != descriptor.expected_bytes) {
        std::filesystem::remove(part_path, ec);
        result.final_state = DownloadState::Failed;
        result.error_message = "SIZE_MISMATCH: expected " + std::to_string(descriptor.expected_bytes) +
                               ", got " + std::to_string(final_part_size);
        return result;
    }

    if (progress_cb) {
        DownloadProgress p;
        p.bytes_received = final_part_size;
        p.total_bytes = descriptor.expected_bytes;
        p.state = DownloadState::Verifying;
        progress_cb(p);
    }

    std::string actual_hash = avs::core::compute_sha256_file(part_path);
    std::string expected_hash = descriptor.sha256;
    std::transform(actual_hash.begin(), actual_hash.end(), actual_hash.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    std::transform(expected_hash.begin(), expected_hash.end(), expected_hash.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });

    if (actual_hash != expected_hash) {
        std::filesystem::remove(part_path, ec);
        result.final_state = DownloadState::Failed;
        result.error_message = "SHA256_MISMATCH: expected " + descriptor.sha256 + ", got " + actual_hash;
        return result;
    }

    std::filesystem::path final_dest_path = destination_dir / descriptor.filename;
    avs::core::atomic_publish_file(part_path, final_dest_path);
    (void)ModelManager::write_verified_receipt(final_dest_path, descriptor);

    result.success = true;
    result.final_state = DownloadState::Completed;
    result.final_path = final_dest_path;
    result.bytes_downloaded = final_part_size;

    if (progress_cb) {
        DownloadProgress p;
        p.bytes_received = final_part_size;
        p.total_bytes = descriptor.expected_bytes;
        p.state = DownloadState::Completed;
        progress_cb(p);
    }

    return result;
#else
    (void)url;
    (void)destination_dir;
    (void)progress_cb;
    (void)cancel_token;
    result.error_message = "macOS/POSIX native HTTP downloader not enabled on this host target";
    return result;
#endif
}

} // namespace avs::models

