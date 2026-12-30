#!/usr/bin/env ruby
# frozen_string_literal: true
#
# Project surgery for picture notifications (PrinterPilot wave 3, feature c).
#
# Adds the `PrinterPilotNotifications` Notification Service Extension target, which fetches the print's picture for a push
# and attaches it, plus the shared Swift files it compiles. Kept in the repo, like `add_widget_target.rb`, so the next
# person can see exactly what was done to the project file and RE-RUN it after a merge conflict in `project.pbxproj`
# rather than hand-editing one.
#
# Idempotent: every add checks for an existing entry first, and the build settings are re-applied on every run, so running
# it twice is a no-op and running it after a conflict repairs the target.
#
# Needs the `xcodeproj` gem (installed on the Mac mini).
#
# SIGNING. The extension's only entitlement is the Keychain access group it shares with the app
# (`$(AppIdentifierPrefix)com.owlkaltd.printerpilot.shared`), which every profile on the team grants (`TEAM.*`). It asks for
# NO App Group, deliberately: Apple's API cannot assign one to a new bundle id (see `add_widget_target.rb`), and asking for
# an entitlement nothing grants fails the archive. A release archive is signed manually by `build_and_upload.sh`, which
# fills `$(PP_NOTIFICATIONS_PROFILE)` with the newest App Store profile for `com.owlkaltd.printerpilot.notifications`.

require 'xcodeproj'

ROOT = File.expand_path('..', __dir__)
PROJECT = File.join(ROOT, 'PrinterPilot.xcodeproj')
TARGET = 'PrinterPilotNotifications'
BUNDLE_ID = 'com.owlkaltd.printerpilot.notifications'

# Compiled into BOTH the app and the extension: the same source files, no copies. The app needs them anyway (the Keychain
# stores and the relay), and having the picture logic in the app is what lets `PrinterPilotTests` test it.
SHARED_FILES = %w[
  PrinterPilot/Shared/SharedKeychain.swift
  PrinterPilot/Shared/NoticePicture.swift
  PrinterPilot/Hub/RelayIdentity.swift
  PrinterPilot/Hub/RelayTransport.swift
  PrinterPilot/Hub/RelayLink.swift
  PrinterPilot/Hub/RelayCrypto.swift
  PrinterPilot/Shared/ResumeOnce.swift
].freeze

# The app only: the thumbnail a push's picture is drawn with, on alert rows, bell cards and the Home strip.
APP_FILES = %w[
  PrinterPilot/Features/Alerts/NoticeThumbnail.swift
].freeze

EXTENSION_FILES = %w[
  PrinterPilotNotifications/NotificationService.swift
].freeze

TEST_FILES = %w[
  PrinterPilotTests/SharedKeychainTests.swift
  PrinterPilotTests/NoticePictureTests.swift
  PrinterPilotTests/AlertPictureTests.swift
].freeze

project = Xcodeproj::Project.open(PROJECT)
app = project.targets.find { |t| t.name == 'PrinterPilot' } or abort 'no PrinterPilot target'
tests = project.targets.find { |t| t.name == 'PrinterPilotTests' } or abort 'no test target'
share = project.targets.find { |t| t.name == 'PrinterPilotShare' } or abort 'no share target'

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
  abort "missing #{path}" unless File.exist?(File.join(ROOT, path))
  ref = file_ref(project, path)
  return ref if target.source_build_phase.files_references.include?(ref)

  target.add_file_references([ref])
  puts "  + #{path} -> #{target.name}"
  ref
end

ext = project.targets.find { |t| t.name == TARGET }
if ext.nil?
  ext = project.new_target(:app_extension, TARGET, :ios, '26.0')
  puts "created target #{TARGET}"
else
  puts "target #{TARGET} already present"
end

app_release = app.build_configurations.find { |c| c.name == 'Release' }.build_settings
share_debug = share.build_configurations.find { |c| c.name == 'Debug' }.build_settings
ext.build_configurations.each do |config|
  s = config.build_settings
  s['DEVELOPMENT_TEAM'] = share_debug['DEVELOPMENT_TEAM']
  s['CODE_SIGN_STYLE'] = 'Automatic'
  s['CODE_SIGN_ENTITLEMENTS'] = 'PrinterPilotNotifications/PrinterPilotNotifications.entitlements'
  s['IPHONEOS_DEPLOYMENT_TARGET'] = '26.0'
  s['TARGETED_DEVICE_FAMILY'] = '1'
  s['PRODUCT_BUNDLE_IDENTIFIER'] = BUNDLE_ID
  s['PRODUCT_NAME'] = '$(TARGET_NAME)'
  s['INFOPLIST_FILE'] = 'PrinterPilotNotifications/Info.plist'
  s['INFOPLIST_KEY_CFBundleDisplayName'] = 'PrinterPilot'
  s['GENERATE_INFOPLIST_FILE'] = 'YES'
  s['SKIP_INSTALL'] = 'YES'
  s['SWIFT_VERSION'] = '5.0'
  s['SWIFT_EMIT_LOC_STRINGS'] = 'YES'
  # The extension's version must equal the app's or App Store validation refuses the build.
  s['CURRENT_PROJECT_VERSION'] = app_release['CURRENT_PROJECT_VERSION'] || share_debug['CURRENT_PROJECT_VERSION']
  s['MARKETING_VERSION'] = app_release['MARKETING_VERSION'] || share_debug['MARKETING_VERSION']
  s['SDKROOT'] = 'iphoneos'
  s['LD_RUNPATH_SEARCH_PATHS'] = ['$(inherited)', '@executable_path/Frameworks', '@executable_path/../../Frameworks']
  # Empty in every local and simulator build, where Automatic signing applies; filled by build_and_upload.sh.
  s['PROVISIONING_PROFILE_SPECIFIER'] = '$(PP_NOTIFICATIONS_PROFILE)'
end

SHARED_FILES.each do |p|
  add_source(project, app, p)
  add_source(project, ext, p)
end
APP_FILES.each { |p| add_source(project, app, p) }
EXTENSION_FILES.each { |p| add_source(project, ext, p) }
TEST_FILES.each { |p| add_source(project, tests, p) if File.exist?(File.join(ROOT, p)) }

file_ref(project, 'PrinterPilotNotifications/Info.plist')
file_ref(project, 'PrinterPilotNotifications/PrinterPilotNotifications.entitlements')

embed = app.build_phases.find do |phase|
  phase.is_a?(Xcodeproj::Project::Object::PBXCopyFilesBuildPhase) && phase.name == 'Embed Foundation Extensions'
end
abort 'no Embed Foundation Extensions phase' if embed.nil?

appex = ext.product_reference
unless embed.files_references.include?(appex)
  build_file = embed.add_file_reference(appex)
  build_file.settings = { 'ATTRIBUTES' => ['RemoveHeadersOnCopy'] }
  puts 'embedded appex'
end

unless app.dependencies.any? { |d| d.target == ext }
  app.add_dependency(ext)
  puts 'added app -> notifications dependency'
end

project.save
puts 'saved'
