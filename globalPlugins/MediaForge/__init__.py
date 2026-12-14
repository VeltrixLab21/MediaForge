# -*- coding: UTF-8 -*-

import wx
import globalPluginHandler
import gui
from scriptHandler import script
from logHandler import log

from . import config_manager
from . import notifier


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	"""GlobalPlugin utama untuk add-on MediaForge."""

	scriptCategory = "MediaForge"

	def __init__(self):
		super().__init__()
		self._menuItem = None
		self._dialog = None
		self._notifier = notifier.StatusNotifier()
		config_manager.ensureConfigSpec()
		self._ensureDownloadFolders()
		self._installMenu()
		log.debug("MediaForge: GlobalPlugin initialized")

	def _ensureDownloadFolders(self) -> None:
		"""Ensure Downloads\\MediaForge along with video and audio subfolders exist."""
		try:
			from . import downloader
			downloader.ensureDefaultDownloadFolders()
		except Exception:
			log.debugWarning("MediaForge: failed to create default download folders", exc_info=True)

	def _installMenu(self) -> None:
		"""Add MediaForge item to NVDA Tools menu."""
		try:
			toolsMenu = gui.mainFrame.sysTrayIcon.toolsMenu
			self._menuItem = toolsMenu.Append(
				wx.ID_ANY,
				"&MediaForge...",
				"Open MediaForge main menu",
			)
			gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, self._onOpenDialog, self._menuItem)
		except Exception:
			log.debugWarning("MediaForge: failed to add item to NVDA Tools menu", exc_info=True)

	def _removeMenu(self) -> None:
		"""Remove menu item when plugin reloads or terminates."""
		if self._menuItem is None:
			return
		try:
			toolsMenu = gui.mainFrame.sysTrayIcon.toolsMenu
			gui.mainFrame.sysTrayIcon.Unbind(wx.EVT_MENU, self._menuItem)
			toolsMenu.Remove(self._menuItem)
		except Exception:
			log.debugWarning("MediaForge: failed to remove item from NVDA Tools menu", exc_info=True)
		finally:
			self._menuItem = None

	def _onOpenDialog(self, evt) -> None:
		"""Open MediaForge main menu dialog."""
		self.openDownloaderDialog()

	def openDownloaderDialog(self) -> None:
		"""Focus main menu if already open or create a new instance."""
		if self._dialog is not None:
			try:
				if self._dialog:
					self._dialog.Raise()
					self._dialog.SetFocus()
					return
			except Exception:
				self._dialog = None

		try:
			from . import main_menu_dialog
			self._dialog = main_menu_dialog.MainMenuDialog(
				parent=gui.mainFrame,
				statusNotifier=self._notifier,
				onCloseCallback=self._onDialogClosed,
			)
			self._dialog.Show()
			self._dialog.Raise()
		except Exception:
			log.error("MediaForge: failed to open main menu", exc_info=True)
			self._notifier.announceError("An error occurred while opening MediaForge.")

	def _onDialogClosed(self) -> None:
		"""Clear dialog reference after closing."""
		self._dialog = None

	@script(
		description="Open MediaForge main menu",
		category="MediaForge",
	)
	def script_openDownloader(self, gesture) -> None:
		"""Input gesture script configurable by the user in NVDA Input Gestures."""
		wx.CallAfter(self.openDownloaderDialog)

	def terminate(self) -> None:
		"""Clean up resources when NVDA exits or reloads plugins."""
		try:
			if self._dialog is not None:
				try:
					if hasattr(self._dialog, "requestCleanup"):
						self._dialog.requestCleanup()
					self._dialog.Destroy()
				except Exception:
					log.debugWarning("MediaForge: failed to close dialog during terminate", exc_info=True)
				finally:
					self._dialog = None
		finally:
			self._removeMenu()
			super().terminate()