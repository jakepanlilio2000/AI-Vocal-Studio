#include "avs/pal/process_supervisor.hpp"

namespace avs::pal {

#if !defined(_WIN32) && !defined(__APPLE__)
std::unique_ptr<IProcessSupervisor> create_platform_process_supervisor() {
    return nullptr;
}
#endif

} // namespace avs::pal

