#include "avs/core/ndjson_v2.hpp"
#include "avs/worker/onnx_separator.hpp"
#include "avs/worker/qualification.hpp"
#include "avs/worker/whisper_transcriber.hpp"

#include <iostream>
#include <string>
#include <variant>

using namespace avs::core;
using namespace avs::worker;

int main() {
    RequestIdTracker tracker;
    OnnxSeparator separator;
    WhisperTranscriber transcriber;

    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.empty()) continue;
        if (line.back() == '\r') line.pop_back();

        if (line.size() > MAX_NDJSON_LINE_BYTES) {
            std::cerr << "Line length exceeds MAX_NDJSON_LINE_BYTES (65536)" << std::endl;
            return 1;
        }

        Envelope envelope;
        try {
            envelope = NdjsonCodec::deserialize(line);
        } catch (const std::exception& ex) {
            ErrorEnvelope err;
            err.request_id = tracker.last_seen_id() + 1;
            err.code = -32700; // Parse error
            err.message = ex.what();
            std::cout << NdjsonCodec::serialize(err) << std::flush;
            continue;
        }

        if (!std::holds_alternative<RequestEnvelope>(envelope)) {
            continue;
        }

        const auto& req = std::get<RequestEnvelope>(envelope);
        if (!tracker.validate_and_record(req.request_id)) {
            ErrorEnvelope err;
            err.request_id = req.request_id;
            err.code = -32600; // Invalid Request
            err.message = "Non-monotonic request_id: " + std::to_string(req.request_id);
            std::cout << NdjsonCodec::serialize(err) << std::flush;
            continue;
        }

        try {
            if (req.method == "ping") {
                ResponseEnvelope resp;
                resp.request_id = req.request_id;
                resp.result_json = "{\"pong\":true}";
                std::cout << NdjsonCodec::serialize(resp) << std::flush;
            } else if (req.method == "qualify") {
                auto q_req = WorkerProtocolCodec::parse_qualify_request(req.params_json);
                QualifyResponse q_resp;
                if (q_req.category == "separation") {
                    q_resp = HardwareQualification::qualify_separation();
                } else if (q_req.category == "asr") {
                    q_resp = HardwareQualification::qualify_asr();
                } else {
                    q_resp = HardwareQualification::qualify_video_encoding();
                }
                ResponseEnvelope resp;
                resp.request_id = req.request_id;
                resp.result_json = WorkerProtocolCodec::serialize_qualify_response(q_resp);
                std::cout << NdjsonCodec::serialize(resp) << std::flush;
            } else if (req.method == "separate_2stem") {
                auto sep_req = WorkerProtocolCodec::parse_separate_request(req.params_json);
                auto sep_resp = separator.separate_2stem(sep_req, [&](double frac, const std::string& st, const std::string& msg) {
                    ProgressEnvelope prog;
                    prog.request_id = req.request_id;
                    prog.fraction = frac;
                    prog.stage = st;
                    prog.message = msg;
                    std::cout << NdjsonCodec::serialize(prog) << std::flush;
                });
                ResponseEnvelope resp;
                resp.request_id = req.request_id;
                resp.result_json = WorkerProtocolCodec::serialize_separate_response(sep_resp);
                std::cout << NdjsonCodec::serialize(resp) << std::flush;
            } else if (req.method == "separate_4stem") {
                auto sep_req = WorkerProtocolCodec::parse_separate_request(req.params_json);
                auto sep_resp = separator.separate_4stem(sep_req, [&](double frac, const std::string& st, const std::string& msg) {
                    ProgressEnvelope prog;
                    prog.request_id = req.request_id;
                    prog.fraction = frac;
                    prog.stage = st;
                    prog.message = msg;
                    std::cout << NdjsonCodec::serialize(prog) << std::flush;
                });
                ResponseEnvelope resp;
                resp.request_id = req.request_id;
                resp.result_json = WorkerProtocolCodec::serialize_separate_response(sep_resp);
                std::cout << NdjsonCodec::serialize(resp) << std::flush;
            } else if (req.method == "transcribe") {
                auto t_req = WorkerProtocolCodec::parse_transcribe_request(req.params_json);
                auto t_resp = transcriber.transcribe(t_req, [&](double frac, const std::string& st, const std::string& msg) {
                    ProgressEnvelope prog;
                    prog.request_id = req.request_id;
                    prog.fraction = frac;
                    prog.stage = st;
                    prog.message = msg;
                    std::cout << NdjsonCodec::serialize(prog) << std::flush;
                });
                ResponseEnvelope resp;
                resp.request_id = req.request_id;
                resp.result_json = WorkerProtocolCodec::serialize_transcribe_response(t_resp);
                std::cout << NdjsonCodec::serialize(resp) << std::flush;
            } else {
                ErrorEnvelope err;
                err.request_id = req.request_id;
                err.code = -32601; // Method not found
                err.message = "Method not found: " + req.method;
                std::cout << NdjsonCodec::serialize(err) << std::flush;
            }
        } catch (const std::exception& ex) {
            ErrorEnvelope err;
            err.request_id = req.request_id;
            err.code = -32000;
            err.message = ex.what();
            std::cout << NdjsonCodec::serialize(err) << std::flush;
        }
    }

    return 0;
}

