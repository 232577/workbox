#pragma once

#include <QJsonDocument>
#include <QJsonObject>

namespace workbox::diagnostics_trial {

enum class Event { boardRefresh, fontReleaseHandler, fontReleasePaint };

inline QByteArray encode(Event event, int operation, qint64 elapsedUs) {
    const char* label = "board.refresh";
    switch (event) {
    case Event::fontReleaseHandler: label = "font.release.handler"; break;
    case Event::fontReleasePaint: label = "font.release.paint"; break;
    case Event::boardRefresh: break;
    }
    const QJsonObject data{{"v", 1}, {"event", QString::fromLatin1(label)}, {"operation", operation},
                           {"elapsed_us", elapsedUs}, {"outcome", "ok"}};
    return QJsonDocument(data).toJson(QJsonDocument::Compact);
}

}  // namespace workbox::diagnostics_trial
