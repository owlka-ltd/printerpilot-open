// Prevents a console window appearing alongside the app on Windows in a release build.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    printerpilot_desktop_lib::run()
}
