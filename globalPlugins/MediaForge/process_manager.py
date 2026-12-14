# -*- coding: UTF-8 -*-

import os
import subprocess
import threading
from typing import Callable, Optional
from logHandler import log


class SubprocessController:
	"""Membungkus satu proses anak (subprocess) agar dapat dibatalkan secara aman."""

	def __init__(self):
		self._lock = threading.Lock()
		self._proc: Optional[subprocess.Popen] = None
		self._cancelled = False

	def attach(self, proc: subprocess.Popen) -> None:
		"""Mendaftarkan instance subprocess aktif."""
		with self._lock:
			self._proc = proc
			if self._cancelled:
				self._terminateUnlocked(proc)

	def detach(self) -> None:
		"""Melepas referensi subprocess setelah selesai."""
		with self._lock:
			self._proc = None

	def cancel(self) -> None:
		"""Menandai pembatalan dan menghentikan subprocess aktif bila ada."""
		with self._lock:
			self._cancelled = True
			if self._proc is not None:
				self._terminateUnlocked(self._proc)

	@property
	def isCancelled(self) -> bool:
		"""Mengembalikan True jika proses sudah diminta dibatalkan."""
		with self._lock:
			return self._cancelled

	@staticmethod
	def _terminateUnlocked(proc: subprocess.Popen) -> None:
		"""Menghentikan proses anak dengan aman tanpa memicu error bila sudah keluar."""
		try:
			if proc.poll() is None:
				proc.terminate()
				try:
					proc.wait(timeout=2.0)
				except subprocess.TimeoutExpired:
					proc.kill()
					proc.wait(timeout=2.0)
		except Exception:
			log.debugWarning("ytDownloader: gagal menghentikan subprocess saat pembatalan", exc_info=True)


class BackgroundTaskRunner:
	"""Menjalankan tugas I/O atau subprocess di worker thread terpisah dari main thread NVDA."""

	def __init__(self):
		self._lock = threading.Lock()
		self._currentThread: Optional[threading.Thread] = None
		self._currentController: Optional[SubprocessController] = None
		self._cancelEvent = threading.Event()

	def isRunning(self) -> bool:
		"""Memeriksa apakah ada tugas latar yang sedang berjalan."""
		with self._lock:
			return self._currentThread is not None and self._currentThread.is_alive()

	def cancelCurrent(self) -> bool:
		"""Meminta pembatalan tugas latar yang sedang berjalan."""
		with self._lock:
			self._cancelEvent.set()
			controller = self._currentController
			running = self._currentThread is not None and self._currentThread.is_alive()

		if controller is not None:
			controller.cancel()
		return running

	def startTask(
		self,
		workerFn: Callable[[threading.Event, SubprocessController], None],
		name: str = "ytDownloaderWorker",
	) -> bool:
		"""Menjalankan workerFn di thread latar baru jika tidak ada tugas lain yang aktif."""
		with self._lock:
			if self._currentThread is not None and self._currentThread.is_alive():
				return False

			self._cancelEvent = threading.Event()
			controller = SubprocessController()
			self._currentController = controller

			def _wrappedTarget():
				try:
					workerFn(self._cancelEvent, controller)
				except Exception:
					log.error(f"ytDownloader: error tak terduga pada worker thread '{name}'", exc_info=True)
				finally:
					controller.detach()
					with self._lock:
						if threading.current_thread() is self._currentThread:
							self._currentThread = None
							self._currentController = None

			thread = threading.Thread(target=_wrappedTarget, name=name, daemon=True)
			self._currentThread = thread
			thread.start()
			return True

	def cleanup(self, waitTimeoutSec: float = 2.0) -> None:
		"""Menghentikan proses aktif dan menunggu thread keluar secara aman saat penutupan."""
		self.cancelCurrent()
		with self._lock:
			thread = self._currentThread
		if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
			thread.join(timeout=waitTimeoutSec)


def buildHiddenStartupInfo() -> Optional[subprocess.STARTUPINFO]:
	"""Menyembunyikan jendela konsol hitam saat menjalankan subprocess di Windows."""
	if os.name != "nt":
		return None
	try:
		si = subprocess.STARTUPINFO()
		si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
		si.wShowWindow = subprocess.SW_HIDE
		return si
	except Exception:
		log.debugWarning("ytDownloader: gagal membuat STARTUPINFO tersembunyi", exc_info=True)
		return None