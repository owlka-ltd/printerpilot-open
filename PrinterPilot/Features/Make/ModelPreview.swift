import SwiftUI
import SceneKit
import SceneKit.ModelIO
import ModelIO

/// SEEING THE THING BEFORE YOU PRINT IT.
///
/// It was not, and he is right that it has to be. A tool that makes objects and never shows you one is a
/// dashboard with extra steps.
///
/// This is the cheap half, and deliberately first. Apple's own Model I/O reads STL, and the hub already
/// exports STL for every design it builds, so a model preview is a standard scene view over a file we
/// produce anyway -- no renderer to write. Measured on this Mac against the hub's own output: 1,572
/// vertices, bounding box 20.0 x 20.0 x 20.0 mm, loads and converts to a SceneKit scene.
///
/// The hard half is the SLICED preview -- toolpaths, layer by layer -- because once Orca has run there
/// is no model any more, only moves. That is a separate build and is not pretended at here.
struct ModelPreview: UIViewRepresentable {
    /// A local file. STL, OBJ or USD; the hub exports STL.
    let url: URL
    /// Drawn behind the model. The screen's own background, so the preview does not look like a hole.
    var background: UIColor = UIColor(Theme.surface)

    func makeUIView(context: Context) -> SCNView {
        let v = SCNView()
        v.backgroundColor = background
        v.antialiasingMode = .multisampling2X
        // The customer turns it over by dragging. No buttons: a model you cannot rotate is a picture.
        v.allowsCameraControl = true
        v.autoenablesDefaultLighting = true
        v.scene = ModelPreviewScene.load(url)
        return v
    }

    func updateUIView(_ v: SCNView, context: Context) {
        v.backgroundColor = background
    }
}

/// Turning a file into something to look at, kept out of the view so it can be tested.
enum ModelPreviewScene {
    /// Extensions Model I/O will read. Asked of Model I/O itself rather than hard-coded, so this cannot
    /// claim to open something the OS has stopped supporting.
    static func canShow(_ url: URL) -> Bool {
        MDLAsset.canImportFileExtension(url.pathExtension.lowercased())
    }

    /// The scene, or an empty one. NEVER nil and never a crash: this is a preview, and a model that
    /// will not load must leave the rest of the screen -- the size, the checks, the print button --
    /// working. Losing the picture is a disappointment; losing the screen is a bug.
    static func load(_ url: URL) -> SCNScene {
        guard canShow(url) else { return SCNScene() }
        let asset = MDLAsset(url: url)
        guard asset.count > 0 else { return SCNScene() }
        let scene = SCNScene(mdlAsset: asset)
        centre(scene)
        return scene
    }

    /// Put the model in the middle of its own view.
    ///
    /// Everything the hub builds sits with its base at the origin, as the design vocabulary says ("at:
    /// the bottom centre of the shape"), so without this a tall part hangs off the top of the frame
    /// and a flat one sits on the floor of it. The camera is left to SceneKit, which frames whatever it
    /// is given.
    static func centre(_ scene: SCNScene) {
        let root = scene.rootNode
        let (minB, maxB) = root.boundingBox
        guard maxB.x > minB.x || maxB.y > minB.y || maxB.z > minB.z else { return }
        let mid = SCNVector3((minB.x + maxB.x) / 2, (minB.y + maxB.y) / 2, (minB.z + maxB.z) / 2)
        for child in root.childNodes {
            child.position = SCNVector3(child.position.x - mid.x,
                                        child.position.y - mid.y,
                                        child.position.z - mid.z)
        }
    }
}

/// The preview with its own frame and a sentence when there is nothing to show.
///
/// A 3MF is read by the hub (Model I/O cannot open one at all; see `ModelPreview3MF.swift`) so it can be shown in
/// its colours. Everything else goes through Model I/O on the phone, exactly as before.
struct ModelPreviewCard: View {
    let url: URL?
    var hub: HubAPI? = nil
    var height: CGFloat = 220

    @StateObject private var threeMF = ThreeMFPreviewLoader()

    private var isThreeMF: Bool { url?.pathExtension.lowercased() == "3mf" }

    var body: some View {
        Card(padding: 0) {
            Group {
                if let url, isThreeMF {
                    threeMFBody(url)
                } else if let url, ModelPreviewScene.canShow(url) {
                    ModelPreview(url: url)
                        .accessibilityLabel("A 3D view of the model. Drag to turn it.")
                        .accessibilityIdentifier("modelPreview")
                } else {
                    unavailable(url == nil ? "No model to show yet." : "This file can't be shown as a 3D view.")
                }
            }
            .frame(height: height)
        }
    }

    @ViewBuilder private func threeMFBody(_ url: URL) -> some View {
        Group {
            switch threeMF.state {
            case .ready(let scene):
                SceneModelView(scene: scene)
                    .accessibilityLabel("A 3D view of the model in its colours. Drag to turn it.")
                    .accessibilityIdentifier("modelPreview")
            case .unavailable(let why):
                unavailable(why)
            case .idle, .loading:
                ProgressView().frame(maxWidth: .infinity)
                    .accessibilityIdentifier("modelPreviewLoading")
            }
        }
        .task(id: url) { await threeMF.load(url, hub: hub) }
    }

    private func unavailable(_ sentence: String) -> some View {
        VStack(spacing: 8) {
            LineIcon(name: .workbench, size: 28, stroke: 1.6, color: Theme.muted)
            Text(sentence).font(.ppCaption).foregroundStyle(Theme.muted)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .accessibilityIdentifier("modelPreviewUnavailable")
    }
}
