import SwiftUI
import UIKit

/// The camera, for attaching a photo you take right now rather than one you already have.
///
/// This is the one that matters most in this app. The reason you open the composer is
/// usually that something on the bed looks wrong, and without this the customer has to
/// leave the app, photograph it, come back, and then hunt for it in their library.
///
/// `UIImagePickerController` rather than a hand-built `AVCapturePhotoOutput` camera: it is
/// a few lines, it brings its own review-and-retake step, and it asks for permission at the
/// right moment with the system's own wording. A custom camera would be a lot of code to
/// end up somewhere worse.
struct ComposerCamera: UIViewControllerRepresentable {
    /// Called with the JPEG, or with nil when the customer backed out. Cancelling is not a
    /// failure and must not be reported as one.
    let finished: (Data?) -> Void

    /// Whether a camera exists at all. False on the simulator and on devices without one,
    /// which is why the caller hides the button rather than showing one that opens nothing.
    static var isAvailable: Bool {
        UIImagePickerController.isSourceTypeAvailable(.camera)
    }

    func makeUIViewController(context: Context) -> UIImagePickerController {
        let c = UIImagePickerController()
        // Guarded rather than forced: `sourceType = .camera` on a device without one
        // raises, and a crash while attaching a photo would lose the message the customer
        // had already typed.
        c.sourceType = Self.isAvailable ? .camera : .photoLibrary
        c.delegate = context.coordinator
        return c
    }

    func updateUIViewController(_ controller: UIImagePickerController, context: Context) {}

    func makeCoordinator() -> Coordinator { Coordinator(finished: finished) }

    final class Coordinator: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        private let finished: (Data?) -> Void
        init(finished: @escaping (Data?) -> Void) { self.finished = finished }

        func imagePickerController(_ picker: UIImagePickerController,
                                   didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
            let image = (info[.editedImage] as? UIImage) ?? (info[.originalImage] as? UIImage)
            // 0.8 keeps a print's surface detail legible while staying small enough to send
            // over a home network without a wait. A failed encode reports nil, which the
            // caller treats as a cancel rather than inventing an empty attachment.
            finished(image?.jpegData(compressionQuality: 0.8))
        }

        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) {
            finished(nil)
        }
    }
}
