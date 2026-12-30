import UserNotifications

/// The notification service extension: adds the print's picture to a PrinterPilot push.
///
/// Everything it decides is in `PrinterPilot/Shared/NoticePicture.swift`, which the app's tests drive with fake roads.
/// This class only hands iOS's two calls to it. Whatever goes wrong, the push is delivered as text: the picture is an
/// extra, never a reason to lose or delay the message.
final class NotificationService: UNNotificationServiceExtension {
    private let service = NoticeService()

    override func didReceive(_ request: UNNotificationRequest,
                             withContentHandler contentHandler: @escaping (UNNotificationContent) -> Void) {
        service.didReceive(request.content, deliver: contentHandler)
    }

    override func serviceExtensionTimeWillExpire() {
        service.timeWillExpire()
    }
}
