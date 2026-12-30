#!/usr/bin/env ruby
# frozen_string_literal: true
#
# ONE-SHOT project surgery for the Live Activity work.
#
# Adds the `PrinterPilotWidgets` WidgetKit app-extension target (the Live Activity lives in an
# extension; the app itself cannot render one) plus the new Swift files on both sides. Kept in the
# repo rather than run and deleted so the next person can see exactly what was done to the project
# file, and re-run it after a merge conflict in `project.pbxproj` rather than hand-editing one.
#
# Idempotent: every add checks for an existing entry first, so running it twice is a no-op.
#
# Needs the `xcodeproj` gem (installed on the Mac mini).

require 'xcodeproj'

ROOT = File.expand_path('..', __dir__)
PROJECT = File.join(ROOT, 'PrinterPilot.xcodeproj')
WIDGET_TARGET = 'PrinterPilotWidgets'
WIDGET_BUNDLE_ID = 'com.owlkaltd.printerpilot.widgets'

APP_FILES = %w[
  PrinterPilot/Features/Alerts/AlertFeed.swift
  PrinterPilot/Features/Alerts/AlertReadState.swift
  PrinterPilot/Features/Printers/PrintActivityPlanner.swift
  PrinterPilot/Hub/AlertNotifier.swift
  PrinterPilot/Hub/NotificationAuthorizer.swift
  PrinterPilot/Hub/PrintActivityController.swift
].freeze

# Compiled into BOTH the app and the extension. The split between these two is load-bearing:
# `PrintSnapshot.swift` and `PrintBoard.swift` are Foundation-only and compile on watchOS, where
# ActivityKit does not exist; `PrintActivityAttributes.swift` needs ActivityKit and must not be
# added to any watchOS target.
SHARED_FILES = %w[
  PrinterPilot/Shared/PrintSnapshot.swift
  PrinterPilot/Shared/PrintBoard.swift
  PrinterPilot/Shared/PrintActivityAttributes.swift
].freeze

WIDGET_FILES = %w[
  PrinterPilotWidgets/PrinterPilotWidgetsBundle.swift
  PrinterPilotWidgets/PrintLiveActivity.swift
  PrinterPilotWidgets/PrintBoardWidget.swift
  PrinterPilotWidgets/PrintSurfaceViews.swift
].freeze

TEST_FILES = %w[
  PrinterPilotTests/NotificationCentreTests.swift
  PrinterPilotTests/PrintActivityTests.swift
  PrinterPilotTests/PrintBoardTests.swift
].freeze

project = Xcodeproj::Project.open(PROJECT)
app = project.targets.find { |t| t.name == 'PrinterPilot' } or abort 'no PrinterPilot target'
tests = project.targets.find { |t| t.name == 'PrinterPilotTests' } or abort 'no test target'
share = project.targets.find { |t| t.name == 'PrinterPilotShare' } or abort 'no share target'

# --- group helpers -----------------------------------------------------------------------------

def group_for(project, path)
  parts = path.split('/')[0..-2]
  group = project.main_group
  parts.each do |part|
    nxt = group.children.find { |c| c.is_a?(Xcodeproj::Project::Object::PBXGroup) && (c.path == part || c.display_name == part) }
    nxt ||= group.new_group(part, part)
    group = nxt
  end
  group
end

def file_ref(project, path)
  project.files.find { |f| f.real_path.to_s == File.join(ROOT, path) } ||
    group_for(project, path).new_reference(File.basename(path))
end

def add_source(project, target, path)
  ref = file_ref(project, path)
  return ref if target.source_build_phase.files_references.include?(ref)

  target.add_file_references([ref])
  ref
end

# --- the widget target -------------------------------------------------------------------------

widget = project.targets.find { |t| t.name == WIDGET_TARGET }
if widget.nil?
  widget = project.new_target(:app_extension, WIDGET_TARGET, :ios, '26.0')
  puts "created target #{WIDGET_TARGET}"
else
  puts "target #{WIDGET_TARGET} already present"
end

# Settings are (re)applied every run, not only on creation, so re-running after a merge conflict
# actually repairs them. Mirrors the share extension where the value is not target-specific, so
# the two extensions cannot drift on team, deployment target or signing style.
begin
  share_debug = share.build_configurations.find { |c| c.name == 'Debug' }.build_settings
  widget.build_configurations.each do |config|
    s = config.build_settings
    s['DEVELOPMENT_TEAM'] = share_debug['DEVELOPMENT_TEAM']
    s['CODE_SIGN_STYLE'] = 'Automatic'
    s['IPHONEOS_DEPLOYMENT_TARGET'] = '26.0'
    s['TARGETED_DEVICE_FAMILY'] = '1'
    s['PRODUCT_BUNDLE_IDENTIFIER'] = WIDGET_BUNDLE_ID
    s['PRODUCT_NAME'] = '$(TARGET_NAME)'
    s['INFOPLIST_FILE'] = 'PrinterPilotWidgets/Info.plist'
    s['INFOPLIST_KEY_CFBundleDisplayName'] = 'PrinterPilot'
    s['GENERATE_INFOPLIST_FILE'] = 'YES'
    s['SKIP_INSTALL'] = 'YES'
    s['SWIFT_VERSION'] = '5.0'
    s['SWIFT_EMIT_LOC_STRINGS'] = 'YES'
    s['CURRENT_PROJECT_VERSION'] = share_debug['CURRENT_PROJECT_VERSION']
    s['MARKETING_VERSION'] = share_debug['MARKETING_VERSION']
    s['SDKROOT'] = 'iphoneos'
    s['LD_RUNPATH_SEARCH_PATHS'] = ['$(inherited)', '@executable_path/Frameworks',
                                    '@executable_path/../../Frameworks']
    # NO ENTITLEMENTS, DELIBERATELY, AND THIS IS THE OTHER HALF OF HOLDING THE WIDGET BACK.
    #
    # The Live Activity needs no entitlement at all. The HOME-SCREEN widget needs the App Group, to
    # read the board the app writes -- and no profile granting that group exists for this bundle id,
    # because the App Store Connect API cannot assign an app group (`/v1/appGroups` is 404, the
    # capability reads `settings: null` with no route to populate it) and automatic signing needs an
    # Apple ID that is not signed into Xcode on this machine.
    #
    # Asking for an entitlement nothing grants fails the build, so the target asks for nothing while
    # the widget is held out of `PrinterPilotWidgetsBundle`. `PrinterPilotWidgets.entitlements` is
    # KEPT, unused, as the thing to point back at: restoring the widget is this line plus one in the
    # bundle. An existing App Store profile proves a group-bearing profile is obtainable.
    s.delete('CODE_SIGN_ENTITLEMENTS')
    # Manual signing for a release archive, same as the share extension: Xcode has no Owlka Ltd
    # account on this Mac, so `build_and_upload.sh` resolves profiles itself and passes them in.
    # Without this the archive signs the app and the share extension and then fails on this one.
    s['PROVISIONING_PROFILE_SPECIFIER'] = '$(PP_WIDGETS_PROFILE)'
  end
end

# --- files ------------------------------------------------------------------------------------

APP_FILES.each { |p| add_source(project, app, p) }
SHARED_FILES.each do |p|
  add_source(project, app, p)
  add_source(project, widget, p)
end
WIDGET_FILES.each { |p| add_source(project, widget, p) }
TEST_FILES.each { |p| add_source(project, tests, p) if File.exist?(File.join(ROOT, p)) }

# Referenced by INFOPLIST_FILE / CODE_SIGN_ENTITLEMENTS; added so Xcode shows them.
file_ref(project, 'PrinterPilotWidgets/Info.plist')
file_ref(project, 'PrinterPilotWidgets/PrinterPilotWidgets.entitlements')

# --- embed the extension in the app -----------------------------------------------------------

embed = app.build_phases.find do |phase|
  phase.is_a?(Xcodeproj::Project::Object::PBXCopyFilesBuildPhase) && phase.name == 'Embed Foundation Extensions'
end
abort 'no Embed Foundation Extensions phase' if embed.nil?

appex = widget.product_reference
unless embed.files_references.include?(appex)
  build_file = embed.add_file_reference(appex)
  build_file.settings = { 'ATTRIBUTES' => ['RemoveHeadersOnCopy'] }
  puts 'embedded appex'
end

unless app.dependencies.any? { |d| d.target == widget }
  app.add_dependency(widget)
  puts 'added app -> widget dependency'
end

project.save
puts 'saved'
