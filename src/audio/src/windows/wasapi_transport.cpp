#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif

#include "avs/audio/audio_transport.hpp"
#include "avs/audio/spsc_ring_buffer.hpp"

#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <functiondiscoverykeys_devpkey.h>
#include <avrt.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <iostream>
#include <memory>
#include <mutex>
#include <thread>
#include <vector>

#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "avrt.lib")

namespace avs::audio {

namespace {

std::string wstring_to_utf8(std::wstring_view wstr) {
    if (wstr.empty()) return {};
    int size = WideCharToMultiByte(CP_UTF8, 0, wstr.data(), static_cast<int>(wstr.size()), NULL, 0, NULL, NULL);
    if (size <= 0) return {};
    std::string result(static_cast<size_t>(size), '\0');
    WideCharToMultiByte(CP_UTF8, 0, wstr.data(), static_cast<int>(wstr.size()), result.data(), size, NULL, NULL);
    return result;
}

struct ComInitGuard {
    HRESULT hr;
    ComInitGuard() {
        hr = CoInitializeEx(NULL, COINIT_MULTITHREADED);
    }
    ~ComInitGuard() {
        if (SUCCEEDED(hr)) {
            CoUninitialize();
        }
    }
};

} // namespace

class WasapiTransport final : public IAudioTransport {
public:
    WasapiTransport()
        : ring_(65536) {
    }

    ~WasapiTransport() override {
        stop_playback();
    }

    std::vector<AudioDeviceInfo> list_devices() override {
        ComInitGuard com;
        std::vector<AudioDeviceInfo> devices;

        IMMDeviceEnumerator* enumerator = nullptr;
        HRESULT hr = CoCreateInstance(__uuidof(MMDeviceEnumerator), NULL, CLSCTX_ALL,
                                      __uuidof(IMMDeviceEnumerator), reinterpret_cast<void**>(&enumerator));
        if (FAILED(hr) || !enumerator) {
            return devices;
        }

        IMMDevice* default_device = nullptr;
        std::wstring default_id;
        if (SUCCEEDED(enumerator->GetDefaultAudioEndpoint(eRender, eConsole, &default_device)) && default_device) {
            LPWSTR str_id = nullptr;
            if (SUCCEEDED(default_device->GetId(&str_id)) && str_id) {
                default_id = str_id;
                CoTaskMemFree(str_id);
            }
            default_device->Release();
        }

        IMMDeviceCollection* collection = nullptr;
        if (SUCCEEDED(enumerator->EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE, &collection)) && collection) {
            UINT count = 0;
            collection->GetCount(&count);

            for (UINT i = 0; i < count; ++i) {
                IMMDevice* dev = nullptr;
                if (SUCCEEDED(collection->Item(i, &dev)) && dev) {
                    LPWSTR str_id = nullptr;
                    std::string id_str;
                    if (SUCCEEDED(dev->GetId(&str_id)) && str_id) {
                        id_str = wstring_to_utf8(str_id);
                        CoTaskMemFree(str_id);
                    }

                    std::string name_str = "Audio Output Device";
                    IPropertyStore* props = nullptr;
                    if (SUCCEEDED(dev->OpenPropertyStore(STGM_READ, &props)) && props) {
                        PROPVARIANT var;
                        PropVariantInit(&var);
                        if (SUCCEEDED(props->GetValue(PKEY_Device_FriendlyName, &var)) && var.vt == VT_LPWSTR && var.pwszVal) {
                            name_str = wstring_to_utf8(var.pwszVal);
                        }
                        PropVariantClear(&var);
                        props->Release();
                    }

                    bool is_def = (!default_id.empty() && id_str == wstring_to_utf8(default_id));
                    devices.push_back({id_str, name_str, is_def});
                    dev->Release();
                }
            }
            collection->Release();
        }
        enumerator->Release();

        return devices;
    }

    void select_device(const std::string& device_id) override {
        std::lock_guard<std::mutex> lock(control_mutex_);
        bool was_playing = (state_.load() == TransportState::Playing);
        stop_playback();
        device_id_ = device_id;
        if (was_playing && source_loaded_) {
            start_playback();
        }
    }

    void load_source(int64_t total_frames, AudioReadCallback read_callback) override {
        std::lock_guard<std::mutex> lock(control_mutex_);
        stop_playback();
        total_frames_ = total_frames;
        read_callback_ = std::move(read_callback);
        position_frames_.store(0);
        state_.store(TransportState::Stopped);
        source_loaded_ = true;
        diagnosis_.clear();
    }

    void unload_source() override {
        std::lock_guard<std::mutex> lock(control_mutex_);
        stop_playback();
        total_frames_ = 0;
        read_callback_ = nullptr;
        position_frames_.store(0);
        state_.store(TransportState::Empty);
        source_loaded_ = false;
        diagnosis_.clear();
    }

    void play() override {
        std::lock_guard<std::mutex> lock(control_mutex_);
        if (!source_loaded_ || !read_callback_) {
            return;
        }
        if (state_.load() == TransportState::Playing) {
            return;
        }
        if (position_frames_.load() >= total_frames_) {
            position_frames_.store(0);
        }
        start_playback();
    }

    void pause() override {
        std::lock_guard<std::mutex> lock(control_mutex_);
        if (state_.load() == TransportState::Playing) {
            pause_playback();
        }
    }

    void stop() override {
        std::lock_guard<std::mutex> lock(control_mutex_);
        if (source_loaded_) {
            stop_playback();
            position_frames_.store(0);
            state_.store(TransportState::Stopped);
        }
    }

    void seek(int64_t frame) override {
        std::lock_guard<std::mutex> lock(control_mutex_);
        bool was_playing = (state_.load() == TransportState::Playing);
        if (was_playing) {
            stop_playback();
        }
        position_frames_.store(std::clamp(frame, static_cast<int64_t>(0), total_frames_));
        if (was_playing) {
            start_playback();
        }
    }

    TransportSnapshot snapshot() override {
        TransportSnapshot s;
        s.state = state_.load();
        s.position_frames = position_frames_.load();
        s.total_frames = total_frames_;
        s.sample_rate = PROJECT_SAMPLE_RATE;
        s.device_id = device_id_;
        s.diagnosis = diagnosis_;
        s.underruns = underruns_.load();
        return s;
    }

private:
    std::mutex control_mutex_;
    std::atomic<TransportState> state_{TransportState::Empty};
    std::atomic<int64_t> position_frames_{0};
    int64_t total_frames_{0};
    AudioReadCallback read_callback_;
    bool source_loaded_{false};
    std::string device_id_;
    std::string diagnosis_;
    std::atomic<uint64_t> underruns_{0};

    SpscFloatRingBuffer ring_;
    std::atomic<bool> thread_running_{false};
    std::thread render_thread_;
    std::thread producer_thread_;

    void start_playback() {
        ring_.reset();
        thread_running_.store(true);
        state_.store(TransportState::Playing);

        // Producer thread fills ring buffer ahead of time
        producer_thread_ = std::thread([this]() {
            std::vector<float> read_buf(4096);
            while (thread_running_.load()) {
                if (ring_.available_write() >= read_buf.size()) {
                    int64_t cur_pos = position_frames_.load();
                    if (cur_pos >= total_frames_) {
                        std::this_thread::sleep_for(std::chrono::milliseconds(5));
                        continue;
                    }
                    int64_t frames_to_read = static_cast<int64_t>(read_buf.size() / PROJECT_CHANNELS);
                    frames_to_read = std::min(frames_to_read, total_frames_ - cur_pos);

                    if (read_callback_ && frames_to_read > 0) {
                        int64_t samples_read = read_callback_(cur_pos, read_buf.data(), frames_to_read);
                        if (samples_read > 0) {
                            ring_.write(read_buf.data(), static_cast<size_t>(samples_read));
                            position_frames_.store(cur_pos + (samples_read / PROJECT_CHANNELS));
                        }
                    }
                } else {
                    std::this_thread::sleep_for(std::chrono::milliseconds(2));
                }
            }
        });

        // Audio render thread
        render_thread_ = std::thread([this]() {
            run_wasapi_render();
        });
    }

    void pause_playback() {
        thread_running_.store(false);
        if (producer_thread_.joinable()) producer_thread_.join();
        if (render_thread_.joinable()) render_thread_.join();
        state_.store(TransportState::Paused);
    }

    void stop_playback() {
        thread_running_.store(false);
        if (producer_thread_.joinable()) producer_thread_.join();
        if (render_thread_.joinable()) render_thread_.join();
        if (source_loaded_) {
            state_.store(TransportState::Stopped);
        } else {
            state_.store(TransportState::Empty);
        }
    }

    void run_wasapi_render() {
        ComInitGuard com;
        IMMDeviceEnumerator* enumerator = nullptr;
        if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), NULL, CLSCTX_ALL,
                                    __uuidof(IMMDeviceEnumerator), reinterpret_cast<void**>(&enumerator))) || !enumerator) {
            diagnosis_ = "Failed to create MMDeviceEnumerator";
            return;
        }

        IMMDevice* device = nullptr;
        if (!device_id_.empty()) {
            std::wstring wid(device_id_.begin(), device_id_.end());
            enumerator->GetDevice(wid.c_str(), &device);
        }
        if (!device) {
            enumerator->GetDefaultAudioEndpoint(eRender, eConsole, &device);
        }
        enumerator->Release();

        if (!device) {
            diagnosis_ = "No active audio endpoint available";
            return;
        }

        IAudioClient* client = nullptr;
        if (FAILED(device->Activate(__uuidof(IAudioClient), CLSCTX_ALL, NULL, reinterpret_cast<void**>(&client))) || !client) {
            device->Release();
            diagnosis_ = "Failed to activate IAudioClient";
            return;
        }
        device->Release();

        // 44.1 kHz stereo float format
        WAVEFORMATEXTENSIBLE wfx{};
        wfx.Format.wFormatTag = WAVE_FORMAT_EXTENSIBLE;
        wfx.Format.nChannels = PROJECT_CHANNELS;
        wfx.Format.nSamplesPerSec = PROJECT_SAMPLE_RATE;
        wfx.Format.wBitsPerSample = 32;
        wfx.Format.nBlockAlign = (wfx.Format.nChannels * wfx.Format.wBitsPerSample) / 8;
        wfx.Format.nAvgBytesPerSec = wfx.Format.nSamplesPerSec * wfx.Format.nBlockAlign;
        wfx.Format.cbSize = sizeof(WAVEFORMATEXTENSIBLE) - sizeof(WAVEFORMATEX);
        wfx.Samples.wValidBitsPerSample = 32;
        wfx.dwChannelMask = SPEAKER_FRONT_LEFT | SPEAKER_FRONT_RIGHT;
        wfx.SubFormat = KSDATAFORMAT_SUBTYPE_IEEE_FLOAT;

        REFERENCE_TIME buffer_duration = 500000; // 50 ms buffer
        DWORD stream_flags = AUDCLNT_STREAMFLAGS_EVENTCALLBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM;

        HRESULT hr = client->Initialize(AUDCLNT_SHAREMODE_SHARED, stream_flags, buffer_duration, 0,
                                        reinterpret_cast<WAVEFORMATEX*>(&wfx), NULL);
        if (FAILED(hr)) {
            // Fallback without AUTOCONVERTPCM if older OS
            hr = client->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_EVENTCALLBACK, buffer_duration, 0,
                                    reinterpret_cast<WAVEFORMATEX*>(&wfx), NULL);
        }

        if (FAILED(hr)) {
            client->Release();
            diagnosis_ = "IAudioClient::Initialize failed with hr=" + std::to_string(hr);
            return;
        }

        HANDLE event_handle = CreateEvent(NULL, FALSE, FALSE, NULL);
        if (!event_handle) {
            client->Release();
            return;
        }

        if (FAILED(client->SetEventHandle(event_handle))) {
            CloseHandle(event_handle);
            client->Release();
            return;
        }

        IAudioRenderClient* render_client = nullptr;
        if (FAILED(client->GetService(__uuidof(IAudioRenderClient), reinterpret_cast<void**>(&render_client))) || !render_client) {
            CloseHandle(event_handle);
            client->Release();
            return;
        }

        UINT32 buffer_frame_count = 0;
        client->GetBufferSize(&buffer_frame_count);

        if (FAILED(client->Start())) {
            render_client->Release();
            CloseHandle(event_handle);
            client->Release();
            return;
        }

        while (thread_running_.load()) {
            DWORD wait_res = WaitForSingleObject(event_handle, 50);
            if (wait_res == WAIT_OBJECT_0) {
                UINT32 padding = 0;
                if (FAILED(client->GetCurrentPadding(&padding))) {
                    break;
                }

                UINT32 frames_needed = buffer_frame_count - padding;
                if (frames_needed == 0) {
                    continue;
                }

                BYTE* data_ptr = nullptr;
                if (FAILED(render_client->GetBuffer(frames_needed, &data_ptr)) || !data_ptr) {
                    break;
                }

                size_t samples_needed = static_cast<size_t>(frames_needed) * PROJECT_CHANNELS;
                size_t samples_read = ring_.read(reinterpret_cast<float*>(data_ptr), samples_needed);

                if (samples_read < samples_needed) {
                    // Zero-fill remaining buffer on underrun
                    std::fill_n(reinterpret_cast<float*>(data_ptr) + samples_read, samples_needed - samples_read, 0.0f);
                    underruns_.fetch_add(1, std::memory_order_relaxed);
                }

                render_client->ReleaseBuffer(frames_needed, 0);
            }
        }

        client->Stop();
        render_client->Release();
        CloseHandle(event_handle);
        client->Release();
    }
};

std::unique_ptr<IAudioTransport> create_native_transport() {
    return std::make_unique<WasapiTransport>();
}

} // namespace avs::audio

#endif

