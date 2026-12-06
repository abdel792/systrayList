# -*- coding: utf-8 -*-
# List of SysTray elements - Global Plugin for NVDA
# Authors:
# Rui Fontes <rui.fontes@tiflotecnia.com>
# Rui Batista <ruiandrebatista@gmail.com>
# Masamitsu Misono <misono@nvsupport.org>
# Joseph Lee <joseph.lee22590@gmail.com>
# Shortcut: NVDA+f11
# Copyright 2013-2026, released under GPL.

import wx
import globalPluginHandler
import globalVars
import scriptHandler
from scriptHandler import script
import NVDAObjects
import winUser
import windowUtils
import UIAHandler
import ctypes
import gui
import addonHandler

addonHandler.initTranslation()


def mouseEvents(location, *events):
	if not location:
		return
	x, y = int(location[0] + location[2] / 2), int(location[1] + location[3] / 2)
	# Move the cursor to the center of the element.
	winUser.setCursorPos(x, y)
	# Simulate pressing mouse button events.
	for event in events:
		winUser.mouse_event(event, 0, 0, 0, 0)


def _isClockElement(el, client, clsName=""):
	if clsName == "SystemTray.OmniButton":
		return True
	try:
		walker = client.RawViewWalker
		child = walker.GetFirstChildElement(el)
		while child is not None:
			try:
				aid = child.CurrentAutomationId or ""
				if aid in ("TimeInnerTextBlock", "DateInnerTextBlock"):
					return True
			except Exception:
				pass
			child = walker.GetNextSiblingElement(child)
	except Exception:
		pass
	return False


def _isOverflowButtonElement(el, client):
	# Locale-independent check: look for the chevron glyph (\ue971) on child elements.
	try:
		walker = client.RawViewWalker
		child = walker.GetFirstChildElement(el)
		while child is not None:
			try:
				if (child.CurrentName or "") == "\ue971":
					return True
			except Exception:
				pass
			child = walker.GetNextSiblingElement(child)
	except Exception:
		pass
	return False


def _activateOverflowButton(uiaElement, location):
	if not location:
		return
	x = int(location[0] + location[2] / 2)
	y = int(location[1] + location[3] / 2)
	winUser.setCursorPos(x, y)
	if uiaElement is not None:
		try:
			patternObj = uiaElement.GetCurrentPattern(UIAHandler.UIA_InvokePatternId)
			if patternObj:
				invokePattern = patternObj.QueryInterface(UIAHandler.IUIAutomationInvokePattern)
				invokePattern.Invoke()
				return
		except Exception:
			pass
	# Fall back to a single left mouse click if UIA Invoke is unavailable.
	winUser.mouse_event(winUser.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
	winUser.mouse_event(winUser.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	def __init__(self):
		super(GlobalPlugin, self).__init__()
		# The dialog instance is initially None.
		# We only create it the first time the script is called.
		self._systrayListDialog = None

	def terminate(self):
		# Destroy the window on plugin deletion to prevent issues when reloading the plugin.
		try:
			if self._systrayListDialog:
				self._systrayListDialog.Destroy()
		except (AttributeError, RuntimeError):
			pass

	def _findAccessibleLeafsFromWindowClassPath(self, windowClassPath):
		# Create a list of (obj.name, obj.location) tuples.
		h, FindWindowEx = 0, winUser.user32.FindWindowExW
		for element in windowClassPath:
			h = FindWindowEx(h, 0, element, 0)
		leafs = []
		if not h:
			return leafs
		o = NVDAObjects.IAccessible.getNVDAObjectFromEvent(h, -4, 1)
		# When o.next is None, there are no more objects on the systray.
		while o is not None:
			if o.name:
				leafs.append((o.name, o.location))
			o = o.next
		return leafs

	def _findAccessibleLeafsFromWindowClassPath11(self, windowClassPath):
		# Create a list of (obj.name, obj.location) tuples.
		h = 0
		for className in windowClassPath:
			h = ctypes.windll.user32.FindWindowExA(h, 0, className, 0)
		leafs = []
		if not h:
			return leafs
		rootObj = NVDAObjects.IAccessible.getNVDAObjectFromEvent(h, -4, 0)
		firstChild = rootObj.firstChild if rootObj else None
		children = firstChild.children if firstChild else []
		for o in children:
			if o.name:
				leafs.append((o.name, o.location))
		return leafs

	def _findAccessibleSystemTrayLeafs_UIA(self):
		"""
		Retrieve System Tray buttons via UI Automation (Windows 11 22H2 / 26H2+).
		Returns tuples of (cleanName, location, uiaElement, isOverflowButton).
		"""
		leafs = []
		shell = winUser.FindWindow("Shell_TrayWnd", None)
		if not shell:
			return leafs
		client = UIAHandler.handler.clientObject
		root = client.ElementFromHandle(shell)
		if not root:
			return leafs
		cond = client.CreatePropertyCondition(
			UIAHandler.UIA_AutomationIdPropertyId,
			"SystemTrayIcon",
		)
		elements = root.FindAll(UIAHandler.TreeScope_Descendants, cond)
		if not elements:
			return leafs
		for i in range(elements.Length):
			el = elements.GetElement(i)
			if not el:
				continue
			try:
				clsName = el.CurrentClassName or ""
				# Exclude "Show desktop" and the clock button.
				if clsName == "SystemTray.ShowDesktopButton" or _isClockElement(el, client, clsName):
					continue
				name = (el.CurrentName or "").strip()
				rect = el.CurrentBoundingRectangle
			except Exception:
				continue
			if not name:
				continue
			cleanName = " - ".join(line.strip() for line in name.splitlines() if line.strip())
			width = max(0, rect.right - rect.left)
			height = max(0, rect.bottom - rect.top)
			location = (rect.left, rect.top, width, height)
			isOverflow = _isOverflowButtonElement(el, client)
			leafs.append((cleanName, location, el, isOverflow))
		return leafs


	def _findAccessibleLeafsFromWindowClassPath11_22h2(self):
		"""
		Create a list of (obj.name, obj.location) tuples.
		"""
		# Try UIA first (required on Windows 11 26H2 build 26300.10075+ where TrayNotifyWnd/InputSite
		# no longer expose icons via IAccessible).
		leafs = self._findAccessibleSystemTrayLeafs_UIA()
		if leafs:
			return leafs
		# Fallback to legacy IAccessible InputSite lookup.
		h = winUser.FindWindow("Shell_TrayWnd", None)
		if not h:
			return []
		try:
			hwnd = windowUtils.findDescendantWindow(
				h,
				visible=None,
				controlID=None,
				className="Windows.UI.Input.InputSite.WindowClass",
			)
		except LookupError:
			hwnd = 0
		if not hwnd:
			return []
		rootObj = NVDAObjects.IAccessible.getNVDAObjectFromEvent(hwnd, -4, 0)
		children = rootObj.children if rootObj else []
		leafs = []
		for o in range(1, len(children)):
			if children[o].name:
				leafs.append((children[o].name.strip(), children[o].location))
		return leafs

	@script(
		# Translators: Message to be announced during Keyboard Help
		description=_(
			"Shows the list of buttons on the System Tray. If pressed twice quickly, shows the items on the taskbar.",
		),
		# Translators: Name of the section in "Input gestures" dialog.
		category=_("Systray list"),
		gesture="kb:NVDA+f11",
	)
	def script_createList(self, gesture):
		if scriptHandler.getLastScriptRepeatCount() == 0:
			self._createSystrayList()
		else:
			self._createTaskList()

	def _createSystrayList(self):
		path = ("shell_TrayWnd", "TrayNotifyWnd", "SysPager", "ToolbarWindow32")
		path11 = ("shell_TrayWnd", "TrayNotifyWnd", "Windows.UI.Composition.DesktopWindowContentBridge")
		try:
			from winVersion import getWinVer, WinVersion

			win11_22h2 = getWinVer() >= WinVersion(major=10, minor=0, build=22621)
			win11 = getWinVer() >= WinVersion(major=10, minor=0, build=22000)
		except ImportError:
			win11_22h2 = False
			win11 = False
		if win11_22h2:
			objects = self._findAccessibleLeafsFromWindowClassPath11_22h2()
		elif win11:
			objects = self._findAccessibleLeafsFromWindowClassPath11(path11)
		else:
			objects = self._findAccessibleLeafsFromWindowClassPath(path)
		self._createObjectsWindow(objects, _("System Tray List"), _("Icons on the System Tray:"))

	def _createTaskList(self):
		from winVersion import getWinVer, WinVersion

		win11_25h2 = getWinVer() >= WinVersion(major=10, minor=0, build=26200)
		if win11_25h2:
			objects = self._findAccessibleTaskbarLeafs_win11_25H2()
		else:
			objects = self._findAccessibleLeafsFromWindowClassPath(
				("Shell_TrayWnd", "RebarWindow32", "MSTaskSwWClass", "MSTaskListWClass"),
			)
		self._createObjectsWindow(
			objects,
			_("Taskbar List"),
			_("Icons of running applications on the taskbar:"),
		)

	def _findAccessibleTaskbarLeafs_UIA(self):
		"""
		Retrieve Taskbar application buttons via UI Automation.
		"""
		leafs = []
		shell = winUser.FindWindow("Shell_TrayWnd", None)
		if not shell:
			return leafs
		client = UIAHandler.handler.clientObject
		root = client.ElementFromHandle(shell)
		if not root:
			return leafs
		cond = client.CreatePropertyCondition(
			UIAHandler.UIA_ClassNamePropertyId,
			"Taskbar.TaskListButtonAutomationPeer",
		)
		elements = root.FindAll(UIAHandler.TreeScope_Descendants, cond)
		if not elements:
			return leafs
		for i in range(elements.Length):
			el = elements.GetElement(i)
			try:
				name = (el.CurrentName or "").strip()
				rect = el.CurrentBoundingRectangle
			except Exception:
				continue
			if not name:
				continue
			width = max(0, rect.right - rect.left)
			height = max(0, rect.bottom - rect.top)
			location = (rect.left, rect.top, width, height)
			leafs.append((name, location))
		return leafs

	def _findAccessibleTaskbarLeafs_win11_25H2(self):
		"""
		Create a list of (obj.name, obj.location) tuples.
		"""
		# Try UIA first (for Windows 11 26H2 build 26300.10075+).
		leafs = self._findAccessibleTaskbarLeafs_UIA()
		if leafs:
			return leafs
		# Fallback to legacy IAccessible InputSite lookup.
		h = winUser.FindWindow("Shell_TrayWnd", None)
		if not h:
			return []
		try:
			hwnd = windowUtils.findDescendantWindow(
				h,
				visible=None,
				controlID=None,
				className="Windows.UI.Input.InputSite.WindowClass",
			)
		except LookupError:
			hwnd = 0
		if not hwnd:
			return []
		rootObj = NVDAObjects.IAccessible.getNVDAObjectFromEvent(hwnd, -4, 0)
		children = rootObj.children if rootObj else []
		taskbar = children[0].children if len(children) > 0 else []
		leafs = []
		for o in range(1, len(taskbar)):
			if taskbar[o].name:
				leafs.append((taskbar[o].name, taskbar[o].location))
		return leafs

	def _createObjectsWindow(self, objects, title, label):
		if globalVars.appArgs.secure:
			return
		# Create the window on the first call.
		if not self._systrayListDialog:
			self._systrayListDialog = SystrayListDialog(gui.mainFrame, objects)
		# Update the list in the dialog.
		self._systrayListDialog.updateSystray(objects, title, label)
		# Show the window if it is hidden.
		if not self._systrayListDialog.IsShown():
			gui.mainFrame.prePopup()
			self._systrayListDialog.Show()
			gui.mainFrame.postPopup()


class SystrayListDialog(wx.Dialog):
	def __init__(self, parent, systray, title=""):
		self.systray = systray
		super(SystrayListDialog, self).__init__(parent, title=title)
		# Create interface.
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		tasksSizer = wx.BoxSizer(wx.VERTICAL)
		# Create a label and a list view for systray entries.
		self.tasksLabel = wx.StaticText(self, -1)
		tasksSizer.Add(self.tasksLabel)
		self.listBox = wx.ListBox(self, wx.NewIdRef(), style=wx.LB_SINGLE, size=(550, 250))
		tasksSizer.Add(self.listBox, proportion=8)
		mainSizer.Add(tasksSizer)
		# Create buttons in a horizontal row.
		buttonsSizer = wx.BoxSizer(wx.HORIZONTAL)
		leftClickButtonID = wx.NewIdRef()
		# Translators: A button on the system tray list dialog to perform left mouse click.
		leftClickButton = wx.Button(self, leftClickButtonID, _("&Left Click"))
		buttonsSizer.Add(leftClickButton)
		leftDoubleClickButtonID = wx.NewIdRef()
		# Translators: A button in the system tray list dialog to perform left double mouse click.
		leftDoubleClickButton = wx.Button(self, leftDoubleClickButtonID, _("Left &Double Click"))
		buttonsSizer.Add(leftDoubleClickButton)
		rightClickButtonID = wx.NewIdRef()
		# Translators: A button on the system tray list dialog to perform right mouse click.
		rightClickButton = wx.Button(self, rightClickButtonID, _("&Right Click"))
		buttonsSizer.Add(rightClickButton)
		cancelButton = wx.Button(self, wx.ID_CANCEL)
		buttonsSizer.Add(cancelButton)
		# Bind the buttons to perform mouse clicks.
		self.Bind(
			wx.EVT_BUTTON,
			self.makeBindingClickFunction(winUser.MOUSEEVENTF_LEFTDOWN, winUser.MOUSEEVENTF_LEFTUP),
			id=leftClickButtonID,
		)
		self.Bind(
			wx.EVT_BUTTON,
			self.makeBindingClickFunction(
				winUser.MOUSEEVENTF_LEFTDOWN,
				winUser.MOUSEEVENTF_LEFTUP,
				winUser.MOUSEEVENTF_LEFTDOWN,
				winUser.MOUSEEVENTF_LEFTUP,
			),
			id=leftDoubleClickButtonID,
		)
		self.Bind(
			wx.EVT_BUTTON,
			self.makeBindingClickFunction(winUser.MOUSEEVENTF_RIGHTDOWN, winUser.MOUSEEVENTF_RIGHTUP),
			id=rightClickButtonID,
		)
		self.Bind(wx.EVT_BUTTON, self.onClose, id=wx.ID_CANCEL)
		mainSizer.Add(buttonsSizer)
		mainSizer.Fit(self)
		self.SetSizer(mainSizer)
		leftDoubleClickButton.SetDefault()
		self.CenterOnScreen()

	def onClose(self, evt):
		self.Destroy()

	def makeBindingClickFunction(self, *events):
		def func(event):
			index = self.listBox.GetSelections()
			if index and 0 <= index[0] < len(self.systray):
				item = self.systray[index[0]]
				location = item[1]
				uiaElement = item[2] if len(item) > 2 else None
				isOverflow = item[3] if len(item) > 3 else False
				self.Hide()
				if location:
					if isOverflow:
						wx.CallLater(60, _activateOverflowButton, uiaElement, location)
					else:
						wx.CallLater(50, mouseEvents, location, *events)
			else:
				self.Hide()

		return func

	def updateSystray(self, systray, title, label):
		# Clear the label, otherwise a jumble of labels will be shown on screen and via screen review.
		self.tasksLabel.SetLabel("")
		self.SetTitle(title)
		self.systray = systray
		if self.systray:
			self.tasksLabel.SetLabel(label)
			self.listBox.SetItems([obj[0] for obj in self.systray])
			self.listBox.Select(0)
			self.listBox.SetFocus()
		else:
			self.tasksLabel.SetLabel(_("No icons found on the System Tray."))
			self.listBox.SetItems([])
