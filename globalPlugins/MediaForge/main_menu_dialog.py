# -*- coding: UTF-8 -*-

import os
import subprocess
from typing import Callable, Optional
import wx
from logHandler import log

from . import downloader
from . import notifier


class MainMenuDialog(wx.Dialog):
	"""Main menu dialog: navigate with Up/Down arrows and press Enter to open."""

	_MENU_ITEMS = [
		("Download Video / Audio & Playlist", "download"),
		("Audio & Video Utilities", "media_tools"),
		("Download Subtitles / Transcript", "subtitle"),
		("Open Output Folder", "open_folder"),
	]

	def __init__(
		self,
		parent: Optional[wx.Window],
		statusNotifier: Optional[notifier.StatusNotifier] = None,
		onCloseCallback: Optional[Callable[[], None]] = None,
	):
		super().__init__(
			parent,
			title="MediaForge — Main Menu",
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
		)
		self._notifier = statusNotifier or notifier.StatusNotifier()
		self._onCloseCallback = onCloseCallback
		self._isClosing = False
		self._activeChildDialog: Optional[wx.Dialog] = None

		self._buildControls()
		self._layoutControls()
		self._bindEvents()

		self.SetMinSize((440, 260))
		self.Fit()
		self.CentreOnScreen()
		wx.CallAfter(self._menuList.SetFocus)

	def _buildControls(self) -> None:
		panel = self

		self._menuLabel = wx.StaticText(panel, label="&Menu:")
		self._menuList = wx.ListBox(
			panel,
			choices=[title for title, _ in self._MENU_ITEMS],
			name="Main Menu",
			style=wx.LB_SINGLE,
		)
		self._menuList.SetSelection(0)

		self._openBtn = wx.Button(panel, id=wx.ID_OK, label="&Open")
		self._openBtn.SetDefault()
		self._closeBtn = wx.Button(panel, id=wx.ID_CANCEL, label="&Close")

	def _layoutControls(self) -> None:
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		pad = 8

		mainSizer.Add(self._menuLabel, flag=wx.LEFT | wx.RIGHT | wx.TOP, border=pad)
		mainSizer.Add(
			self._menuList,
			proportion=1,
			flag=wx.EXPAND | wx.ALL,
			border=pad,
		)

		btnRow = wx.BoxSizer(wx.HORIZONTAL)
		btnRow.Add(self._openBtn, flag=wx.RIGHT, border=pad)
		btnRow.AddStretchSpacer()
		btnRow.Add(self._closeBtn)
		mainSizer.Add(btnRow, flag=wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, border=pad)

		self.SetSizer(mainSizer)

	def _bindEvents(self) -> None:
		self._menuList.Bind(wx.EVT_LISTBOX_DCLICK, self._onOpenSelected)
		self._menuList.Bind(wx.EVT_KEY_DOWN, self._onListKeyDown)
		self._openBtn.Bind(wx.EVT_BUTTON, self._onOpenSelected)
		self._closeBtn.Bind(wx.EVT_BUTTON, self._onCloseButton)
		self.Bind(wx.EVT_CLOSE, self._onWindowClose)

	def _onListKeyDown(self, evt) -> None:
		if evt.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			self._openSelectedMenu()
			return
		evt.Skip()

	def _onOpenSelected(self, evt) -> None:
		self._openSelectedMenu()

	def _openSelectedMenu(self) -> None:
		if self._isClosing:
			return
		idx = self._menuList.GetSelection()
		if idx < 0 or idx >= len(self._MENU_ITEMS):
			return

		actionKey = self._MENU_ITEMS[idx][1]
		if actionKey == "open_folder":
			self._openDownloadFolder()
		else:
			self._launchSubDialog(actionKey)

	def _launchSubDialog(self, key: str) -> None:
		if self._activeChildDialog is not None:
			try:
				if self._activeChildDialog:
					self._activeChildDialog.Raise()
					self._activeChildDialog.SetFocus()
					return
			except Exception:
				self._activeChildDialog = None

		dlg: Optional[wx.Dialog] = None
		try:
			if key == "download":
				from . import ui_dialog
				dlg = ui_dialog.DownloaderDialog(
					parent=self,
					statusNotifier=self._notifier,
					onCloseCallback=self._onChildClosed,
				)
			elif key == "media_tools":
				from . import media_tools_dialog
				dlg = media_tools_dialog.MediaToolsDialog(
					parent=self,
					statusNotifier=self._notifier,
					onCloseCallback=self._onChildClosed,
				)
			else:
				from . import subtitles_dialog
				dlg = subtitles_dialog.SubtitlesDialog(
					parent=self,
					statusNotifier=self._notifier,
					onCloseCallback=self._onChildClosed,
				)
		except Exception:
			log.error(f"MediaForge: failed to construct sub-dialog {key}", exc_info=True)
			self._notifier.announceError(f"Failed to open {key} dialog.")
			return

		try:
			self._activeChildDialog = dlg
			dlg.Show()
			dlg.Raise()
		except Exception:
			log.error(f"MediaForge: failed to show sub-dialog {key}", exc_info=True)
			self._activeChildDialog = None
			try:
				dlg.Destroy()
			except Exception:
				pass
			self._notifier.announceError("Failed to display the selected menu.")

	def _onChildClosed(self) -> None:
		self._activeChildDialog = None
		if not self._isClosing and self:
			try:
				self.Raise()
				self._menuList.SetFocus()
			except Exception:
				pass

	def _openDownloadFolder(self) -> None:
		try:
			baseDir, _, _ = downloader.ensureDefaultDownloadFolders()
			if os.name == "nt":
				os.startfile(baseDir)
			else:
				subprocess.Popen(["xdg-open", baseDir])
			self._notifier.announce(f"Opening folder {baseDir}.")
		except Exception:
			log.error("MediaForge: failed to open output folder", exc_info=True)
			self._notifier.announceError("Unable to open the output folder.")

	def _onCloseButton(self, evt) -> None:
		self.Close()

	def _onWindowClose(self, evt) -> None:
		self._isClosing = True
		if self._activeChildDialog is not None:
			try:
				if hasattr(self._activeChildDialog, "requestCleanup"):
					self._activeChildDialog.requestCleanup()
				self._activeChildDialog.Destroy()
			except Exception:
				log.debugWarning("MediaForge: failed to close sub-dialog from main menu", exc_info=True)
			finally:
				self._activeChildDialog = None

		if callable(self._onCloseCallback):
			try:
				self._onCloseCallback()
			except Exception:
				log.debugWarning("MediaForge: error in main menu onCloseCallback", exc_info=True)
		self.Destroy()

	def requestCleanup(self) -> None:
		self._isClosing = True
		if self._activeChildDialog is not None:
			try:
				if hasattr(self._activeChildDialog, "requestCleanup"):
					self._activeChildDialog.requestCleanup()
				self._activeChildDialog.Destroy()
			except Exception:
				pass
			finally:
				self._activeChildDialog = None