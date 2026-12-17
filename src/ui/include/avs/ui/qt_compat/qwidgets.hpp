#pragma once

#include "qwidget_base.hpp"
#include <functional>
#include <string>

class QPushButton : public QWidget {
public:
    explicit QPushButton(const std::string& text = "", QWidget* parent = nullptr)
        : QWidget(parent), text_(text) {}

    void setText(const std::string& text) { text_ = text; }
    [[nodiscard]] const std::string& text() const noexcept { return text_; }

    void setCheckable(bool checkable) { checkable_ = checkable; }
    [[nodiscard]] bool isCheckable() const noexcept { return checkable_; }

    void setChecked(bool checked) { checked_ = checked; }
    [[nodiscard]] bool isChecked() const noexcept { return checked_; }

    void click() {
        if (on_click_) on_click_();
    }

    void set_clicked_handler(std::function<void()> cb) {
        on_click_ = std::move(cb);
    }

private:
    std::string text_;
    bool checkable_{false};
    bool checked_{false};
    std::function<void()> on_click_;
};

class QLabel : public QWidget {
public:
    explicit QLabel(const std::string& text = "", QWidget* parent = nullptr)
        : QWidget(parent), text_(text) {}

    void setText(const std::string& text) { text_ = text; }
    [[nodiscard]] const std::string& text() const noexcept { return text_; }

private:
    std::string text_;
};

class QSlider : public QWidget {
public:
    explicit QSlider(Qt::Orientation orientation = Qt::Horizontal, QWidget* parent = nullptr)
        : QWidget(parent), orientation_(orientation) {}

    void setRange(int min_val, int max_val) { min_ = min_val; max_ = max_val; }
    [[nodiscard]] int minimum() const noexcept { return min_; }
    [[nodiscard]] int maximum() const noexcept { return max_; }

    void setValue(int val) {
        val_ = val;
        if (on_value_changed_) on_value_changed_(val_);
    }
    [[nodiscard]] int value() const noexcept { return val_; }

    void set_value_changed_handler(std::function<void(int)> cb) {
        on_value_changed_ = std::move(cb);
    }

private:
    Qt::Orientation orientation_{Qt::Horizontal};
    int min_{0};
    int max_{100};
    int val_{0};
    std::function<void(int)> on_value_changed_;
};

class QProgressBar : public QWidget {
public:
    explicit QProgressBar(QWidget* parent = nullptr) : QWidget(parent) {}

    void setRange(int min_val, int max_val) { min_ = min_val; max_ = max_val; }
    void setValue(int val) { val_ = val; }
    [[nodiscard]] int value() const noexcept { return val_; }

private:
    int min_{0};
    int max_{100};
    int val_{0};
};

class QLineEdit : public QWidget {
public:
    explicit QLineEdit(const std::string& text = "", QWidget* parent = nullptr)
        : QWidget(parent), text_(text) {}

    void setText(const std::string& text) { text_ = text; }
    [[nodiscard]] const std::string& text() const noexcept { return text_; }

    void setPlaceholderText(const std::string& ph) { placeholder_ = ph; }
    [[nodiscard]] const std::string& placeholderText() const noexcept { return placeholder_; }

private:
    std::string text_;
    std::string placeholder_;
};

class QComboBox : public QWidget {
public:
    explicit QComboBox(QWidget* parent = nullptr) : QWidget(parent) {}

    void addItem(const std::string& text) { items_.push_back(text); }
    [[nodiscard]] size_t count() const noexcept { return items_.size(); }
    [[nodiscard]] std::string currentText() const {
        if (current_idx_ < items_.size()) return items_[current_idx_];
        return "";
    }
    void setCurrentIndex(size_t idx) { current_idx_ = idx; }
    [[nodiscard]] size_t currentIndex() const noexcept { return current_idx_; }

private:
    std::vector<std::string> items_;
    size_t current_idx_{0};
};

class QTabWidget : public QWidget {
public:
    explicit QTabWidget(QWidget* parent = nullptr) : QWidget(parent) {}

    void addTab(QWidget* widget, const std::string& label) {
        tabs_.push_back({widget, label});
    }
    [[nodiscard]] size_t count() const noexcept { return tabs_.size(); }
    [[nodiscard]] size_t currentIndex() const noexcept { return current_idx_; }
    void setCurrentIndex(size_t idx) { current_idx_ = idx; }

    [[nodiscard]] std::string tabText(size_t idx) const {
        if (idx < tabs_.size()) return tabs_[idx].second;
        return "";
    }

    [[nodiscard]] QWidget* widget(size_t idx) const {
        if (idx < tabs_.size()) return tabs_[idx].first;
        return nullptr;
    }

private:
    std::vector<std::pair<QWidget*, std::string>> tabs_;
    size_t current_idx_{0};
};

class QDialog : public QWidget {
public:
    explicit QDialog(QWidget* parent = nullptr) : QWidget(parent) {}

    virtual int exec() {
        show();
        return result_;
    }
    void accept() { result_ = 1; hide(); }
    void reject() { result_ = 0; hide(); }
    [[nodiscard]] int result() const noexcept { return result_; }

private:
    int result_{0};
};

class QMainWindow : public QWidget {
public:
    explicit QMainWindow(QWidget* parent = nullptr) : QWidget(parent) {}

    void setCentralWidget(QWidget* widget) { central_widget_ = widget; }
    [[nodiscard]] QWidget* centralWidget() const noexcept { return central_widget_; }

private:
    QWidget* central_widget_{nullptr};
};

class QApplication {
public:
    QApplication(int& argc, char** argv) : argc_(argc), argv_(argv) {}
    int exec() { return 0; }
private:
    int argc_;
    char** argv_;
};

class QDesktopServices {
public:
    static bool openUrl(const std::string& url) {
        (void)url;
        return true;
    }
};

