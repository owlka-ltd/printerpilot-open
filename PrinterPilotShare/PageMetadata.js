// Runs inside Safari, in the customer's own session, when they choose PrinterPilot from the share sheet.
// It reads only what the page already shows (title, picture, author, licence) and hands it to the
// extension. It requests nothing and sends nothing anywhere.
var PrinterPilotPageMetadata = function() {};
PrinterPilotPageMetadata.prototype = {
    run: function(args) {
        var out = {};
        try {
            var meta = function(sel) {
                var e = document.querySelector(sel);
                return e ? (e.getAttribute("content") || "") : "";
            };
            out.url = document.location.href;
            out.title = meta('meta[property="og:title"]') || document.title || "";
            out.thumbnail = meta('meta[property="og:image"]') || meta('meta[name="twitter:image"]');
            out.author = meta('meta[name="author"]') || meta('meta[property="article:author"]');
            var lic = document.querySelector('a[rel~="license"]');
            out.license = lic ? ((lic.textContent || lic.href || "").trim()) : "";
        } catch (e) {}
        args.completionFunction(out);
    },
    finalize: function(args) {}
};
var ExtensionPreprocessingJS = new PrinterPilotPageMetadata();
