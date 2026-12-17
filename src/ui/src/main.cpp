#include "avs/ui/studio_window.hpp"
#include "QApplication"

int main(int argc, char* argv[]) {
    QApplication app(argc, argv);
    avs::ui::StudioWindow window;
    window.show();
    return app.exec();
}

