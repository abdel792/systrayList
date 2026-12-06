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
from winVersion import getWinVer, WinVersion

# from UIAHandler import handler
# import comtypes
from comtypes import COMError
import gui
import addonHandler

addonHandler.initTranslation()


def isWin11():
	return getWinVer() >= WinVersion(major=10, minor=0, build=22000)


def mouseEvents(location, *events):
	x, y = int(location[0] + location[2] / 2), int(location[1] + location[3] / 2)
	# move the cursor
	winUser.setCursorPos(x, y)
	# simulation of pressing mouse button
	for event in events:
		winUser.mouse_event(event, 0, 0, 0, 0)


def invokeUIAElement(element):
	"""
	Activate a UIA element with its Invoke pattern.
	Returns False if the element can't be invoked, so the caller can fall back to a mouse click.
	"""
	from UIAHandler import UIA

	try:
		pattern = element.GetCurrentPattern(UIA.UIA_InvokePatternId)
		if not pattern:
			return False
		pattern.QueryInterface(UIA.IUIAutomationInvokePattern).Invoke()
	except COMError:
		return False
	return True


def activate(item, events, useInvoke):
	# item is (name, location, UIA element or None).
	# Some Windows 11 taskbar buttons, such as "Show hidden icons", ignore simulated mouse clicks.
	if useInvoke and item[2] is not None and invokeUIAElement(item[2]):
		return
	mouseEvents(item[1], *events)


def _isExcludedSystemTrayElement(element, client, className):
	if className in ("SystemTray.OmniButton", "SystemTray.ShowDesktopButton"):
		return True
	try:
		walker = client.RawViewWalker
		child = walker.GetFirstChildElement(element)
		while child is not None:
			try:
				automationId = child.CurrentAutomationId or ""
				if automationId in ("TimeInnerTextBlock", "DateInnerTextBlock"):
					return True
			except (COMError, ValueError):
				pass
			try:
				child = walker.GetNextSiblingElement(child)
			except (COMError, ValueError):
				break
	except (COMError, ValueError):
		pass
	return False


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	def __init__(self):
		super(GlobalPlugin, self).__init__()
		# The dialog instance is initially None.
		# We only create it the first time the script is called.
		self._systrayListDialog = None

	def terminate(self):
		# Destroy the window on plugin deletion just to make sure it goes away
		# (to prevent strange things when reloading plugin)
		try:
			if self._systrayListDialog:
				self._systrayListDialog.Destroy()
		except (AttributeError, RuntimeError):
			pass

	def _findAccessibleLeafsFromWindowClassPath(self, windowClassPath):
		# Create a list of (obj.name, obj.location, None)
		h, FindWindowEx = 0, winUser.user32.FindWindowExW
		for element in windowClassPath:
			h = FindWindowEx(h, 0, element, 0)
		leafs = []
		o = NVDAObjects.IAccessible.getNVDAObjectFromEvent(h, -4, 1)
		# When o.next is None it means that there is no more objects on the systray.
		while o is not None:
			if o.name:
				leafs.append((o.name, o.location, None))
			o = o.next
		return leafs

	def _findTaskbarUIALeafs(self, classNamePrefix):
		"""
		Create a list of (name, location, element) for the UIA elements on the Windows 11 taskbar
		whose class name starts with classNamePrefix.
		Finding them by class name (Taskbar.TaskListButtonAutomationPeer and SystemTray.*)
		does not depend on the layout of the taskbar, which changes between Windows 11 releases
		(since 26H2 the taskbar buttons and the system tray buttons share a single container).
		"""
		import UIAHandler

		if not UIAHandler.handler:
			return []
		h = winUser.FindWindow("Shell_TrayWnd", None)
		if not h:
			return []
		client = UIAHandler.handler.clientObject
		TreeScope_Descendants = 4
		try:
			elements = client.ElementFromHandle(h).FindAll(
				TreeScope_Descendants,
				client.CreateTrueCondition(),
			)
		except COMError:
			return []
		leafs = []
		filterSystemTray = classNamePrefix == "SystemTray."
		for i in range(elements.Length if elements else 0):
			element = elements.GetElement(i)
			try:
				className = element.CurrentClassName or ""
				if not className.startswith(classNamePrefix):
					continue
				if filterSystemTray and _isExcludedSystemTrayElement(element, client, className):
					continue
				name = element.CurrentName or ""
				rect = element.CurrentBoundingRectangle
			except COMError:
				continue
			# Some names span several lines (e.g. network status); show them on one line.
			name = ", ".join(line.strip() for line in name.splitlines() if line.strip())
			if not name:
				continue
			location = (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
			leafs.append((name, location, element))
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
		if isWin11():
			objects = self._findTaskbarUIALeafs("SystemTray.")
		else:
			objects = self._findAccessibleLeafsFromWindowClassPath(
				("Shell_TrayWnd", "TrayNotifyWnd", "SysPager", "ToolbarWindow32"),
			)
		self._createObjectsWindow(objects, _("System Tray List"), _("Icons on the System Tray:"))

	def _createTaskList(self):
		if isWin11():
			objects = self._findTaskbarUIALeafs("Taskbar.TaskListButtonAutomationPeer")
		else:
			objects = self._findAccessibleLeafsFromWindowClassPath(
				("Shell_TrayWnd", "RebarWindow32", "MSTaskSwWClass", "MSTaskListWClass"),
			)
		self._createObjectsWindow(
			objects,
			_("Taskbar List"),
			_("Icons of running applications on the taskbar:"),
		)

	def _createObjectsWindow(self, objects, title, label):
		if globalVars.appArgs.secure:
			return
		# If this is the first call create the Window
		if not self._systrayListDialog:
			self._systrayListDialog = SystrayListDialog(gui.mainFrame, objects)
		# Update the list in the dialog
		self._systrayListDialog.updateSystray(objects, title, label)
		# Show the window if it is hidden
		if not self._systrayListDialog.IsShown():
			gui.mainFrame.prePopup()
			self._systrayListDialog.Show()
			gui.mainFrame.postPopup()


class SystrayListDialog(wx.Dialog):
	def __init__(self, parent, systray, title=""):
		self.systray = systray
		super(SystrayListDialog, self).__init__(parent, title=title)
		# Create interface
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		tasksSizer = wx.BoxSizer(wx.VERTICAL)
		# Create a label and a list view for systray entries
		# Label is above the list view.
		self.tasksLabel = wx.StaticText(self, -1)
		tasksSizer.Add(self.tasksLabel)
		self.listBox = wx.ListBox(self, wx.NewIdRef(), style=wx.LB_SINGLE, size=(550, 250))
		tasksSizer.Add(self.listBox, proportion=8)
		mainSizer.Add(tasksSizer)
		# Create buttons.
		# Buttons are in a horizontal row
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
		# Bind the buttons to perform mouse clicks
		# The "makeBindingClicFunction" just returns a function
		# that performs the passed events. Functional programming at its best.
		# Except for Cancel button that should destroy this dialog.
		self.Bind(
			wx.EVT_BUTTON,
			self.makeBindingClickFunction(
				winUser.MOUSEEVENTF_LEFTDOWN,
				winUser.MOUSEEVENTF_LEFTUP,
				useInvoke=True,
			),
			id=leftClickButtonID,
		)
		self.Bind(
			wx.EVT_BUTTON,
			self.makeBindingClickFunction(
				winUser.MOUSEEVENTF_LEFTDOWN,
				winUser.MOUSEEVENTF_LEFTUP,
				winUser.MOUSEEVENTF_LEFTDOWN,
				winUser.MOUSEEVENTF_LEFTUP,
				useInvoke=True,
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

	def makeBindingClickFunction(self, *events, useInvoke=False):
		def func(event):
			index = self.listBox.GetSelection()
			# Hide the dialog and bring the taskbar to the foreground before clicking.
			# If the click lands while focus is still inside NVDA, Windows plays the error sound.
			self.Hide()
			taskbar = winUser.FindWindow("Shell_TrayWnd", None)
			if taskbar:
				winUser.setForegroundWindow(taskbar)
			if 0 <= index < len(self.systray):
				wx.CallLater(100, activate, self.systray[index], events, useInvoke)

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
