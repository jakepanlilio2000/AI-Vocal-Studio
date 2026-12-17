#include "avs/pal/secret_store.hpp"

namespace avs::pal {

#if !defined(_WIN32) && !defined(__APPLE__)
std::unique_ptr<ISecretStore> create_platform_secret_store() {
    return create_mock_secret_store();
}
#endif

} // namespace avs::pal

