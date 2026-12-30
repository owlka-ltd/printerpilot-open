import Foundation
@testable import PrinterPilot

/// Defaults for TEST DOUBLES ONLY. The production protocol has none, on purpose: a default that answered "not
/// available" is how the relay silently lost features. This extension lives in the test module, so it is invisible to
/// `RelayHubClient`, `HTTPHubClient` and `MockHub` (all in the app module), which must implement every method.
/// A double that overrides nothing it does not care about stays short; it can never mask a missing production method.
extension HubAPI {
    func aiSearchStream(description: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish(throwing: HubError.notFound) } }
    func aiSearchHistory() async throws -> [AISearchPast] { throw HubError.notFound }
    func aiSearchHistoryEntry(id: String) async throws -> AISearchPastFull { throw HubError.notFound }
    func aiSearchHistoryDelete(id: String) async throws { throw HubError.notFound }
    func analytics(printerId: String) async throws -> PrinterAnalytics { throw HubError.notFound }
    func objects(printerId: String) async throws -> PrintObjectsResponse { throw HubError.notFound }
    func files(printerId: String) async throws -> [HubFile] { throw HubError.notFound }
    func fileMetadata(printerId: String, path: String) async throws -> FileMetadata { throw HubError.notFound }
    func fileTools(printerId: String, path: String) async throws -> FileTools { throw HubError.notFound }
    func recentJobs(printerId: String) async throws -> [JobSummary] { throw HubError.notFound }
    func clearAlerts(printerId: String, scope: AlertClearScope) async throws { throw HubError.notFound }
    func clearAlert(printerId: String, alertId: String) async throws { throw HubError.notFound }
    func overview() async throws -> HubOverview { throw HubError.notFound }
    func setPrinterOrder(_ ids: [String]) async throws -> [String] { throw HubError.notFound }
    func restoreAlert(printerId: String, alertId: String) async throws -> Bool { throw HubError.notFound }
    func retryControls(printerId: String) async throws -> ControlsRetryAnswer { throw HubError.notFound }
    func updateNotificationPrefs(_ prefs: NotificationPrefsPayload) async throws { throw HubError.notFound }
    func notificationPrefs() async throws -> HubNotificationPrefs { throw HubError.notFound }
    func setAICheck(printerId: String, on: Bool) async throws -> HubNotificationPrefs { throw HubError.notFound }
    func library() async throws -> [LibraryItem] { throw HubError.notFound }
    func cadIsAvailable() async -> Bool { false }
    func bedMesh(printerId: String) async throws -> BedMesh { throw HubError.notFound }
    func printerMacros(printerId: String, includeSecrets: Bool) async throws -> PrinterMacros { throw HubError.notFound }
    func printerConfigFiles(printerId: String) async throws -> PrinterConfigFiles { throw HubError.notFound }
    func printerConfigFile(printerId: String, path: String, includeSecrets: Bool) async throws -> PrinterConfigText { throw HubError.notFound }
    func vendorSource(printerId: String) async throws -> VendorSourceList { throw HubError.notFound }
    func fetchVendorSource(printerId: String, repo: String, path: String) async throws -> VendorSourceFile { throw HubError.notFound }
    func ledgerAttempts(printerId: String) async throws -> [LedgerAttempt] { throw HubError.notFound }
    func ledgerBedMesh(attemptId: String) async throws -> BedMeshRecord { throw HubError.notFound }
    func ledgerSettings(attemptId: String) async throws -> PrintSettingsRecord { throw HubError.notFound }
    func setUsableParts(attemptId: String, usable: Int, attempted: Int) async throws -> LedgerAttempt { throw HubError.notFound }
    func printerFilament(printerId: String) async throws -> PrinterFilament { throw HubError.notFound }
    func weighReel(id: String, _ weighIn: FilamentWeighIn) async throws -> FilamentReel { throw HubError.notFound }
    func createReel(_ reel: FilamentNewReel) async throws -> FilamentReel { throw HubError.notFound }
    func setReelColour(printerId: String, slot: Int, hex: String) async throws -> FilamentReel { throw HubError.notFound }
    func setFullness(printerId: String, slot: Int, fraction: Double) async throws -> PrinterFilament.Slot { throw HubError.notFound }
    func cadDesigns() async throws -> [CadDesignSummary] { throw HubError.notFound }
    func cadRevision(design: String, revision: String) async throws -> CadRevision { throw HubError.notFound }
    func createCadDesign(part: [String: Any], intent: String) async throws -> CadRevision { throw HubError.notFound }
    func importModel(fileURL: URL?, origin: ModelOrigin) async throws -> LibraryItem { throw HubError.notFound }
    // Designs step by step.
    func cadVocabulary() async throws -> CadVocabularyDoc { throw HubError.notFound }
    func cadDesign(id: String) async throws -> CadDesignDetail { throw HubError.notFound }
    func changeCadDesign(design: String, parent: String?, change: CadChange, intent: String?) async throws -> CadRevision { throw HubError.notFound }
    func addCadAsset(design: String, data: Data) async throws -> CadAsset { throw HubError.notFound }
    func cadExport(design: String, revision: String, format: String) async throws -> Data { throw HubError.notFound }
    func cadPrintTime(design: String, revision: String) async throws -> CadJobInfo { throw HubError.notFound }
    func cadJob(id: String) async throws -> CadJobInfo { throw HubError.notFound }
    func preview3MF(fileURL: URL) async throws -> ModelPreview3MF { throw HubError.notFound }
    func previewModel(path: String?, adaptJob: String?) async throws -> ModelPreview3MF { throw HubError.notFound }
    func toolpathSummary(job: String?, path: String?) async throws -> ToolpathSummary { throw HubError.notFound }
    func toolpathLayers(job: String?, path: String?, from: Int, count: Int, travel: Bool) async throws -> ToolpathWindow { throw HubError.notFound }
    func bedSize(printerId: String) async throws -> BedSize { throw HubError.notFound }
    func askSlice(_ request: SliceRequest) async throws -> AskSliceAnswer { throw HubError.notFound }
    func inspectAdapt(path: String) async throws -> AdaptInspection { throw HubError.notFound }
    func applyAdapt(_ request: AdaptApplyRequest) async throws -> AdaptJob { throw HubError.notFound }
    func adaptJob(id: String) async throws -> AdaptJob { throw HubError.notFound }
    func sliceAdaptJob(id: String) async throws -> AdaptJob { throw HubError.notFound }
    func addCopies(_ request: CopiesRequest) async throws -> CopiesResult { throw HubError.notFound }
    func copiesFit(_ request: FitsRequest) async throws -> FitsAnswer { throw HubError.notFound }
    func sizeTable(_ request: SizeTableRequest) async throws -> SizeTableAnswer { throw HubError.notFound }
    func sizeEstimate(_ request: SizeEstimateRequest) async throws -> SizeEstimateAnswer { throw HubError.notFound }
    func queue() async throws -> QueueSnapshot { throw HubError.notFound }
    func queueCandidates() async throws -> [QueueCandidate] { throw HubError.notFound }
    func addToQueue(_ request: AddToQueueRequest) async throws -> QueueEntry { throw HubError.notFound }
    func removeFromQueue(id: String) async throws { throw HubError.notFound }
    func reorderQueue(_ order: [String]) async throws -> QueueSnapshot { throw HubError.notFound }
    func startQueued(id: String, printerId: String?, sendAnyway: Bool) async throws -> QueueTransfer { throw HubError.notFound }
    func queueTools(id: String, printerId: String) async throws -> FileTools { throw HubError.notFound }
    func printerTrays(printerId: String) async throws -> [LoadedTray] { throw HubError.notFound }
    func startQueuedMapped(id: String, _ request: QueueStartRequest) async throws -> QueueTransfer { throw HubError.notFound }
    func queueTransfer(id: String) async throws -> QueueTransfer { throw HubError.notFound }
    func llmProviders() async throws -> LLMProviderList { throw HubError.notFound }
    func saveLLMProvider(id: String, _ save: LLMProviderSave) async throws -> LLMProviderInfo { throw HubError.notFound }
    func removeLLMProvider(id: String) async throws { throw HubError.notFound }
    func probeLLMProvider(id: String) async throws -> LLMProbeResult { throw HubError.notFound }
    func claudeAccounts() async throws -> ClaudeAccounts { throw HubError.notFound }
    func startClaudeLogin(signIn: String?) async throws -> ClaudeLoginStart { throw HubError.notFound }
    func completeClaudeLogin(code: String) async throws -> ClaudeAccounts { throw HubError.notFound }
    func useClaudeSignIn(id: String) async throws -> ClaudeAccounts { throw HubError.notFound }
    func meshyKeyStored() async throws -> Bool { throw HubError.notFound }
    func meshyJobsAvailable() async throws -> Bool? { throw HubError.notFound }
    func startMeshy(prompt: String, printerId: String?) async throws -> MeshyJob { throw HubError.notFound }
    func meshyJob(id: String) async throws -> MeshyJob { throw HubError.notFound }
    func meshyJobs() async throws -> [MeshyJob] { throw HubError.notFound }
    func filePlaces() async throws -> [FilePlace] { throw HubError.notFound }
    func listFolder(path: String) async throws -> FileListing { throw HubError.notFound }
    func downloadMacFile(path: String, name: String) async throws -> URL { throw HubError.notFound }
    func openInFolder(path: String) async throws -> FolderOpenAnswer { throw HubError.notFound }
    func chooseForFile(path: String, choice: FolderChoice) async throws -> FolderChosen { throw HubError.notFound }
    func forgetFolderChoice(path: String) async throws { throw HubError.notFound }
    func recentFiles() async throws -> [RecentFile] { throw HubError.notFound }
    func folderFiles() async throws -> PilotFolder { throw HubError.notFound }
    func saveFile(source: String, target: String) async throws -> FileSaved { throw HubError.notFound }
    func saveFileAs(source: String, name: String) async throws -> FileSaved { throw HubError.notFound }
    func renameFolderFile(path: String, to name: String) async throws -> FileRenamed { throw HubError.notFound }
    func deleteFolderFile(path: String) async throws -> FileTrashed { throw HubError.notFound }
    // The shape library added these three to the protocol after this file was written, and the
    // test doubles stopped conforming. Exactly what the deleted defaults are meant to do: a new
    // capability cannot be forgotten silently, it has to be answered somewhere on purpose.
    func cadShapes() async throws -> ShapeCatalogue { throw HubError.notFound }
    func cadShapeThumbnails(ids: [String]) async throws -> ShapeThumbnailsPage { throw HubError.notFound }
    func cadPreview(kind: String, params: [String: Any]) async throws -> ShapePreview { throw HubError.notFound }
    // Slicing, added to the protocol by the slicer work. Test doubles that do not care about
    // slicing answer "no" here on purpose; the ones that do care override them.
    func slicerSchema() async throws -> SlicerSchema { throw HubError.notFound }
    func slicerPresets(printerId: String) async throws -> SlicerPresets { throw HubError.notFound }
    func slicerPresetValues(printerId: String, machine: String, process: String,
                            filament: String) async throws -> SlicerPresetValues { throw HubError.notFound }
    func startSlice(_ request: SliceRequest) async throws -> SlicerJob { throw HubError.notFound }
    func sliceJob(id: String) async throws -> SlicerJob { throw HubError.notFound }
    func slicePlan(jobId: String) async throws -> SlicePlan { throw HubError.notFound }
    func myPresets(printerId: String) async throws -> [MyPreset] { throw HubError.notFound }
    func createMyPreset(_ draft: MyPresetDraft) async throws -> MyPreset { throw HubError.notFound }
    func updateMyPreset(id: String, _ draft: MyPresetDraft) async throws -> MyPreset { throw HubError.notFound }
    func deleteMyPreset(id: String) async throws { throw HubError.notFound }
    func sliceObjects(modelPath: String, plate: Int?, presets: SliceObjectsPresets?) async throws -> SliceObjects { throw HubError.notFound }
    func calibrations(printerId: String, filament: String?) async throws -> CalibrationList { throw HubError.notFound }
    func startCalibration(test: String, body: Data) async throws -> SlicerJob { throw HubError.notFound }
    // The ask layer. Test doubles that do not care about asking answer "no" here on purpose; the
    // ones that do care override them. Same reason as the CAD and slicer blocks above: with the
    // silent protocol defaults deleted, a new capability has to be answered SOMEWHERE deliberately.
    func askCapabilities() async throws -> AskCapabilities { throw HubError.notFound }
    func askDesign(request: String) async throws -> AskedDesign { throw HubError.notFound }
    func askDesignOptions(request: String, printer: String?, count: Int?, answers: String?) async throws -> CadDesignOptions { throw HubError.notFound }
    func designOptionModel(optionSet: String, option: Int) async throws -> Data { throw HubError.notFound }
    func chooseDesignOption(optionSet: String, option: Int) async throws -> CadRevision { throw HubError.notFound }
    func discardDesignOptions(optionSet: String) async throws { throw HubError.notFound }
    func discardAskedDesign(id: String) async throws { throw HubError.notFound }
    func reviseCadDesign(design: String, instruction: String) async throws -> CadRevisionChange { throw HubError.notFound }
    func revertCadDesign(design: String, to revision: String) async throws -> CadRevision { throw HubError.notFound }
    func askWhy(question: String, subject: AskWhySubject) async throws -> AskWhyAnswer { throw HubError.notFound }
    func chatNewThread() async throws -> ChatThreadRef { throw HubError.notFound }
    func chatSendTurn(thread: String, message: String, filePath: String?, attachmentId: String?) async throws -> ChatTurnTicket { throw HubError.notFound }
    func chatAttach(thread: String, name: String, data: Data) async throws -> ChatAttachmentRef { throw HubError.notFound }
    func chatJob(id: String) async throws -> ChatJobStatus { throw HubError.notFound }
    func chatStop(thread: String) async throws { throw HubError.notFound }
    func chatThreadPage(id: String, from: Int, measuredFrom: Int) async throws -> ChatThreadPage { throw HubError.notFound }
    func chatAttachmentPiece(thread: String, attachment: String, offset: Int, length: Int) async throws -> ChatAttachmentPiece { throw HubError.notFound }
    func chatThreads() async throws -> [ChatThreadSummary] { throw HubError.notFound }
    func chatDeleteThread(id: String) async throws { throw HubError.notFound }
    func askAISearch(description: String) async throws -> AISearchAnswer { throw HubError.notFound }
    func askAISearchSimilar(description: String, id: String) async throws -> AISearchAnswer { throw HubError.notFound }
}
