"""Exercise the persistent UIA helper against stub and native Windows controls."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time

import pytest

from tests.integration.utils.windows_app import UIA_CLIENT, WindowsUIAProcess
from tests.windows_uia_diagnostics import capture_native_environment as _capture_native_environment

STUB_TYPES = r"""
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using Stub;
namespace Stub {
    public class ElementNotAvailableException : Exception { }
    public class AutomationProperty { public string Key; public AutomationProperty(string key) { Key = key; } }
    public class AutomationPattern { public string Key; public AutomationPattern(string key) { Key = key; } }
    public delegate void AutomationPropertyChangedEventHandler(object sender, AutomationPropertyChangedEventArgs args);
    public class AutomationPropertyChangedEventArgs : EventArgs { public object NewValue; }
    public static class Automation {
        public static AutomationPropertyChangedEventHandler Changed;
        public static void AddAutomationPropertyChangedEventHandler(AutomationElement root, TreeScope scope, AutomationPropertyChangedEventHandler handler, params AutomationProperty[] properties) { Changed += handler; }
        public static void RemoveAutomationPropertyChangedEventHandler(AutomationElement root, AutomationPropertyChangedEventHandler handler) { Changed -= handler; }
        public static void Raise(AutomationElement target, string value) { if (Changed != null) Changed(target, new AutomationPropertyChangedEventArgs { NewValue = value }); }
    }
    public enum TreeScope { Children, Descendants, Subtree }
    public abstract class Condition {
        public abstract bool Match(AutomationElement element);
        public static readonly Condition TrueCondition = new All();
    }
    public class All : Condition { public override bool Match(AutomationElement element) { return true; } }
    public class PropertyCondition : Condition {
        private AutomationProperty property; private object value;
        public PropertyCondition(AutomationProperty property, object value) { this.property = property; this.value = value; }
        public override bool Match(AutomationElement element) {
            switch (property.Key) {
                case "type": return Object.Equals(element.Current.ControlType, value);
                case "name": return Object.Equals(element.Current.Name, value);
                case "value": return Object.Equals(State.Value, value);
                case "enabled": return Object.Equals(element.Current.IsEnabled, value);
                case "offscreen": return Object.Equals(element.Current.IsOffscreen, value);
                default: return true;
            }
        }
    }
    public class AndCondition : Condition {
        private Condition[] items;
        public AndCondition(Condition[] items) { this.items = items; }
        public override bool Match(AutomationElement element) { return items.All(item => item.Match(element)); }
    }
    public class OrCondition : Condition {
        private Condition left, right;
        public OrCondition(Condition left, Condition right) { this.left = left; this.right = right; }
        public override bool Match(AutomationElement element) { return left.Match(element) || right.Match(element); }
    }
    public class ControlType {
        public string ProgrammaticName;
        private ControlType(string name) { ProgrammaticName = "ControlType." + name; }
        public static readonly ControlType Button = new ControlType("Button");
        public static readonly ControlType Edit = new ControlType("Edit");
        public static readonly ControlType Text = new ControlType("Text");
        public static readonly ControlType MenuItem = new ControlType("MenuItem");
        public static readonly ControlType Window = new ControlType("Window");
    }
    public class Rect { public int X = 0, Y = 0, Width = 100, Height = 80; }
    public class CurrentInfo {
        public int ProcessId = 123, NativeWindowHandle = 555; public bool IsEnabled = true, IsOffscreen = false;
        public bool HasKeyboardFocus { get { State.Event("focus-check"); return ++State.FocusChecks >= 2; } }
        public string Name; public ControlType ControlType; public Rect BoundingRectangle = new Rect();
    }
    public static class State {
        public static string Value = Environment.GetEnvironmentVariable("UIA_TEST_INITIAL_VALUE") ?? "";
        public static string EditName = Environment.GetEnvironmentVariable("UIA_TEST_EDIT_NAME") ?? "";
        public static int FocusChecks = 0;
        public static bool Opened = false;
        public static void Event(string text) { File.AppendAllText(Environment.GetEnvironmentVariable("UIA_TEST_EVENTS"), text + "\n"); }
    }
    public class AutomationElement {
        public static readonly AutomationProperty ProcessIdProperty = new AutomationProperty("pid");
        public static readonly AutomationProperty ControlTypeProperty = new AutomationProperty("type");
        public static readonly AutomationProperty IsEnabledProperty = new AutomationProperty("enabled");
        public static readonly AutomationProperty IsOffscreenProperty = new AutomationProperty("offscreen");
        public static readonly AutomationProperty NameProperty = new AutomationProperty("name");
        public static readonly AutomationElement RootElement = new AutomationElement(ControlType.Window, "root");
        public static AutomationElement FocusedElement = new AutomationElement(ControlType.Edit, "");
        public CurrentInfo Current;
        public AutomationElement(ControlType type, string name) { Current = new CurrentInfo { ControlType = type, Name = name }; }
        private AutomationElement[] Children() { return new[] { new AutomationElement(ControlType.Button, "Press"), new AutomationElement(ControlType.Edit, State.EditName), new AutomationElement(ControlType.Text, "Ready") }; }
        public AutomationElement[] FindAll(TreeScope scope, Condition condition) {
            if (scope != TreeScope.Children) return Children().Where(condition.Match).ToArray();
            var first = new AutomationElement(ControlType.Window, "window");
            if (!State.Opened) return new[] { first };
            var second = new AutomationElement(ControlType.Window, "popup"); second.Current.NativeWindowHandle = 556;
            return new[] { first, second };
        }
        public AutomationElement FindFirst(TreeScope scope, Condition condition) { return Children().FirstOrDefault(condition.Match); }
        public int[] GetRuntimeId() { return new[] { 123, 456 }; }
        public bool TryGetCurrentPattern(AutomationPattern pattern, out object value) {
            if (pattern.Key == "value" && Current.ControlType == ControlType.Edit) { value = new ValuePattern(); return true; }
            if (pattern.Key == "invoke" && Current.ControlType == ControlType.Button) { value = new InvokePattern(); return true; }
            value = null; return false;
        }
        public void SetFocus() { FocusedElement = this; State.Event("focus"); }
    }
    public class ValuePattern {
        public static readonly AutomationProperty ValueProperty = new AutomationProperty("value");
        public static readonly AutomationPattern Pattern = new AutomationPattern("value");
        public ValueCurrent Current { get { return new ValueCurrent(); } }
    }
    public class ValueCurrent { public string Value { get { return State.Value; } } }
    public class ExpandCollapsePattern { public static readonly AutomationPattern Pattern = new AutomationPattern("expand"); }
    public class InvokePattern { public static readonly AutomationPattern Pattern = new AutomationPattern("invoke"); public void Invoke() { State.Opened = !State.Opened; State.Event("invoke"); } }
    public class SelectionItemPattern { public static readonly AutomationPattern Pattern = new AutomationPattern("selection"); public void Select() { State.Event("select"); } }
    public static class SendKeys { public static void SendWait(string text) { State.Value = ""; foreach (char c in text) { State.Value += c; Automation.Raise(AutomationElement.FocusedElement, State.Value); } State.Event("type"); } }
    public class Bitmap : IDisposable {
        public object Size = new object(); public Bitmap(int width, int height) {} public void Save(string path, object format) { File.WriteAllText(path, "image"); } public void Dispose() {}
    }
    public class Graphics : IDisposable {
        public static Graphics FromImage(Bitmap bitmap) { return new Graphics(); }
        public void CopyFromScreen(int x, int y, int a, int b, object size) {} public void Dispose() {}
    }
    public static class ImageFormat { public static readonly object Png = new object(); }
}
"""


def _wait_for_form_shown(app, helper, timeout):
    deadline = time.monotonic() + timeout
    button_metrics = {}
    for role, name in (
        ("ControlType.Window", "UG UIA contract"),
        ("ControlType.Button", "Press"),
        ("ControlType.Edit", ""),
    ):
        if (code := app.poll()) is not None:
            raise AssertionError(f"Window process exited with {code} before showing its window")
        remaining = max(0.0, min(timeout, deadline - time.monotonic()))
        assert int(helper.request("wait", role, name, str(remaining))) >= 1
        if role == "ControlType.Button":
            button_metrics = dict(helper.last_metrics)
    return button_metrics


def _native_failure_details(app, helper, stderr):
    details = {"form_exit": app.poll(), "wait_metrics": dict(helper.last_metrics)}
    try:
        details["tree"] = helper.request("tree")
    except AssertionError as error:
        details["tree_error"] = str(error)
    try:
        details["native_environment"] = _capture_native_environment(app.pid, helper.proc.pid)
    except Exception as error:
        details["native_environment"] = {"error": str(error)}
    if app.poll() is None:
        app.terminate()
        app.wait(timeout=10)
    stderr.seek(0)
    details["form_stderr"] = stderr.read()
    return details


def test_native_form_wait_stops_immediately_if_the_form_process_exits():
    class Form:
        def poll(self):
            return 17

    with pytest.raises(AssertionError, match="exited.*17"):
        _wait_for_form_shown(Form(), None, timeout=30)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows UI Automation requires native Windows")
def test_powershell_uia_commands_drive_a_real_windows_form(tmp_path, record_property):
    powershell = shutil.which("powershell.exe")
    assert powershell, "Windows PowerShell is required for the UIA helper contract"
    marker = tmp_path / "clicked.txt"
    form = tmp_path / "form.ps1"
    form.write_text(
        textwrap.dedent(
            """\
            Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
            $form = [Windows.Window]::new()
            $form.Title = 'UG UIA contract'
            $form.Topmost = $true
            $form.Width = 400
            $form.Height = 200
            $panel = [Windows.Controls.StackPanel]::new()
            $button = [Windows.Controls.Button]::new()
            $button.Content = 'Press'
            $button.Add_Click({ [IO.File]::WriteAllText($env:UIA_TEST_MARKER, 'clicked') })
            $edit = [Windows.Controls.TextBox]::new()
            [void]$panel.Children.Add($button)
            [void]$panel.Children.Add($edit)
            $form.Content = $panel
            [void]$form.ShowDialog()
            """
        ),
        encoding="utf-8",
    )
    env = {**os.environ, "UIA_TEST_MARKER": str(marker)}
    form_stderr = tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace")
    try:
        app = subprocess.Popen(
            [powershell, "-NoProfile", "-STA", "-File", str(form)],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=form_stderr,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except OSError:
        form_stderr.close()
        raise
    try:
        helper = WindowsUIAProcess(
            [
                powershell,
                "-NoProfile",
                "-NonInteractive",
                "-STA",
                "-File",
                str(UIA_CLIENT),
                "session",
                str(app.pid),
            ]
        )
        try:
            button_metrics = _wait_for_form_shown(app, helper, timeout=30)
            record_property(
                "windows_powershell_5_1_startup", json.dumps(button_metrics, sort_keys=True)
            )
            assert "ControlType.Button\tPress" in helper.request("tree")
            helper.request("click", "ControlType.Button", "Press", "30")
            deadline = time.monotonic() + 10
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert marker.read_text() == "clicked"
            helper.request("invoke", "ControlType.Button", "Press")
            helper.request("click", "ControlType.Edit", "", "30")
            helper.request("type", "hello", "")
            assert int(helper.request("wait", "ControlType.Edit", "hello", "30")) >= 1
            image = tmp_path / "screenshot.png"
            helper.request("screenshot", str(image))
            assert image.stat().st_size > 0
        except Exception as error:
            details = _native_failure_details(app, helper, form_stderr)
            record_property("windows_uia_failure", json.dumps(details, sort_keys=True))
            error.add_note("Native UIA diagnostics: " + json.dumps(details, sort_keys=True))
            raise
        finally:
            helper.close()
        pwsh = shutil.which("pwsh.exe")
        if not pwsh:
            record_property("powershell_7_startup", json.dumps({"status": "not-installed"}))
        else:
            modern = WindowsUIAProcess(
                [
                    pwsh,
                    "-NoProfile",
                    "-NonInteractive",
                    "-STA",
                    "-File",
                    str(UIA_CLIENT),
                    "session",
                    str(app.pid),
                ]
            )
            try:
                try:
                    modern.request("wait", "ControlType.Button", "Press", "30")
                except AssertionError as error:
                    record_property(
                        "powershell_7_startup",
                        json.dumps({"status": "unavailable", "error": str(error)}),
                    )
                else:
                    record_property(
                        "powershell_7_startup", json.dumps(modern.last_metrics, sort_keys=True)
                    )
            finally:
                modern.close()
    finally:
        if app.poll() is None:
            app.terminate()
        app.wait(timeout=10)
        form_stderr.close()
