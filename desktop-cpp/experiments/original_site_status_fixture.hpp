#pragma once
#include <QDir>
#include <QString>
#include <functional>
#include <optional>

std::optional<QDir> workboxStatusFixtureRoot(const QString& path);
const char* workboxStatusTrial(const QDir& root, int port, const std::function<void()>& browserSubmit = {});
