#pragma once

#include <QJsonDocument>
#include <QJsonObject>

namespace workbox::diagnostics_trial {

enum class Event {
    boardRefresh, fontReleaseHandler, fontReleasePaint, deliveryPreflight, deliveryAdmitted,
    deliveryQueueWait, deliveryWorker, deliveryResultPoll, deliveryReadback, deliveryRefresh, deliveryReceipt
};
enum class Outcome { ok, verified, failed, review };

inline QByteArray encode(Event event, int operation, qint64 elapsedUs, Outcome outcome = Outcome::ok) {
    const char* label = "board.refresh";
    switch (event) {
    case Event::fontReleaseHandler: label = "font.release.handler"; break;
    case Event::fontReleasePaint: label = "font.release.paint"; break;
    case Event::deliveryPreflight: label = "delivery.preflight"; break;
    case Event::deliveryAdmitted: label = "delivery.admitted"; break;
    case Event::deliveryQueueWait: label = "delivery.queue_wait"; break;
    case Event::deliveryWorker: label = "delivery.worker"; break;
    case Event::deliveryResultPoll: label = "delivery.result_poll"; break;
    case Event::deliveryReadback: label = "delivery.readback"; break;
    case Event::deliveryRefresh: label = "delivery.refresh"; break;
    case Event::deliveryReceipt: label = "delivery.receipt"; break;
    case Event::boardRefresh: break;
    }
    const char* state = "ok";
    switch (outcome) {
    case Outcome::verified: state = "verified"; break;
    case Outcome::failed: state = "failed"; break;
    case Outcome::review: state = "review"; break;
    case Outcome::ok: break;
    }
    const QJsonObject data{{"v", 1}, {"event", QString::fromLatin1(label)}, {"operation", operation},
                           {"elapsed_us", elapsedUs}, {"outcome", QString::fromLatin1(state)}};
    return QJsonDocument(data).toJson(QJsonDocument::Compact);
}

}  // namespace workbox::diagnostics_trial
