import SwiftUI
import UIKit

/// Montserrat (SIL OFL 1.1, licence bundled in Resources/Fonts/OFL.txt).
enum PPWeight: String {
    case regular = "Montserrat-Regular"
    case medium = "Montserrat-Medium"
    case semibold = "Montserrat-SemiBold"
    case bold = "Montserrat-Bold"

    var systemFallback: Font.Weight {
        switch self {
        case .regular: return .regular
        case .medium: return .medium
        case .semibold: return .semibold
        case .bold: return .bold
        }
    }
}

extension Font {
    /// Montserrat at a size that scales with Dynamic Type. Falls back to the system
    /// font if the bundled file is not registered (never happens in a normal build).
    static func pp(_ weight: PPWeight, _ size: CGFloat, relativeTo style: Font.TextStyle = .body) -> Font {
        if UIFont(name: weight.rawValue, size: size) != nil {
            return .custom(weight.rawValue, size: size, relativeTo: style)
        }
        return .system(size: size, weight: weight.systemFallback)
    }

    static let ppLargeTitle = Font.pp(.bold, 28, relativeTo: .largeTitle)
    static let ppTitle = Font.pp(.bold, 20, relativeTo: .title2)
    static let ppHeadline = Font.pp(.semibold, 16, relativeTo: .headline)
    static let ppBody = Font.pp(.regular, 15, relativeTo: .body)
    static let ppBodyMedium = Font.pp(.medium, 15, relativeTo: .body)
    static let ppCaption = Font.pp(.medium, 12, relativeTo: .caption)
    static let ppCaptionSemi = Font.pp(.semibold, 12, relativeTo: .caption)
    static let ppMicro = Font.pp(.semibold, 10, relativeTo: .caption2)
}

enum PPFonts {
    static let postScriptNames = PPWeight.allNames
}

extension PPWeight {
    static let allNames = ["Montserrat-Regular", "Montserrat-Medium", "Montserrat-SemiBold", "Montserrat-Bold"]
}
