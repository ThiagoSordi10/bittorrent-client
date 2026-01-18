"""Módulo de storage para gerenciamento de arquivos e progresso do download"""

from .disk import DiskStorage
from .resume import ResumeData

__all__ = ['DiskStorage', 'ResumeData']
