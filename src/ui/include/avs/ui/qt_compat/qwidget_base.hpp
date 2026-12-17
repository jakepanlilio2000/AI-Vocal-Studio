#pragma once

#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <vector>

#ifndef signals
#define signals public
#endif
#ifndef slots
#define slots
#endif
#ifndef emit
#define emit
#endif

namespace Qt {
    enum Orientation { Horizontal, Vertical };
    enum AlignmentFlag { AlignLeft, AlignRight, AlignCenter, AlignTop, AlignBottom };
}

class QObject {
public:
    virtual ~QObject() = default;
};

class QLayout;

class QWidget : public QObject {
public:
    explicit QWidget(QWidget* parent = nullptr) : parent_(parent) {}
    virtual ~QWidget() = default;

    QWidget* parentWidget() const noexcept { return parent_; }
    void setParent(QWidget* parent) { parent_ = parent; }

    void setWindowTitle(const std::string& title) { window_title_ = title; }
    [[nodiscard]] const std::string& windowTitle() const noexcept { return window_title_; }

    void setLayout(QLayout* layout) { layout_ = layout; }
    [[nodiscard]] QLayout* layout() const noexcept { return layout_; }

    void show() { visible_ = true; }
    void hide() { visible_ = false; }
    [[nodiscard]] bool isVisible() const noexcept { return visible_; }

    void setEnabled(bool enabled) { enabled_ = enabled; }
    [[nodiscard]] bool isEnabled() const noexcept { return enabled_; }

    void resize(int w, int h) { width_ = w; height_ = h; }
    [[nodiscard]] int width() const noexcept { return width_; }
    [[nodiscard]] int height() const noexcept { return height_; }

    virtual void update() {}

private:
    QWidget* parent_{nullptr};
    QLayout* layout_{nullptr};
    std::string window_title_;
    bool visible_{false};
    bool enabled_{true};
    int width_{800};
    int height_{600};
};

class QLayout : public QObject {
public:
    virtual ~QLayout() = default;
    virtual void addWidget(QWidget* w) { widgets_.push_back(w); }
    [[nodiscard]] const std::vector<QWidget*>& widgets() const noexcept { return widgets_; }
private:
    std::vector<QWidget*> widgets_;
};

class QVBoxLayout : public QLayout {};
class QHBoxLayout : public QLayout {};

