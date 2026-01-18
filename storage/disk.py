import os
import hashlib
from pathlib import Path
from typing import List, Dict, Tuple, Optional, Any
from metainfo.torrent import Torrent


class DiskStorage:
    """
    Manages read/write of pieces to pre-allocated files.
    Supports single-file and multi-file torrents.
    """
    
    def __init__(self, torrent: Torrent, download_dir: str = "."):
        """
        Initialize storage and pre-allocate necessary files.
        
        Args:
            torrent: Parsed Torrent instance
            download_dir: Directory where files will be saved
        """
        self.torrent = torrent
        self.download_dir = Path(download_dir)
        self.piece_length = torrent.piece_length
        self.num_pieces = torrent.num_pieces
        
        # Create base directory if it doesn't exist
        self.download_dir.mkdir(parents=True, exist_ok=True)
        
        # Maps pieces to files and offsets
        self._piece_mapping: List[List[Tuple[Path, int, int]]] = []
        # Format: [(file_path, offset_in_file, length), ...]
        
        # Open file handles (cache)
        self._file_handles: Dict[Path, Any] = {}
        
        # Pre-allocate files and create mapping
        self._initialize_files()
    
    def _initialize_files(self) -> None:
        """Pre-allocate all files and create piece -> file mapping"""
        if self.torrent.is_multi_file:
            self._initialize_multi_file()
        else:
            self._initialize_single_file()
        
        # Create mapping of pieces to files
        self._create_piece_mapping()
    
    def _sanitize_path(self, path: str) -> Path:
        """
        Sanitize file path to prevent directory traversal attacks.
        Ensures all paths are relative to download_dir.
        """
        # Remove any leading slashes or parent directory references
        path = path.lstrip('/').lstrip('\\')
        path = path.replace('..', '').replace('//', '/').replace('\\\\', '\\')
        
        # Resolve path relative to download_dir
        full_path = (self.download_dir / path).resolve()
        
        # Ensure path is within download_dir (prevent path traversal)
        try:
            full_path.relative_to(self.download_dir.resolve())
        except ValueError:
            raise ValueError(f"Path traversal detected: {path}")
        
        return full_path
    
    def _initialize_single_file(self) -> None:
        """Pre-allocate single file"""
        file_info = self.torrent.files[0]
        file_path = self._sanitize_path(file_info['full_path'])
        
        # Create parent directory if needed
        file_path.parent.mkdir(parents=True, exist_ok=True)
        
        # Pre-allocate file
        self._preallocate_file(file_path, file_info['length'])
    
    def _initialize_multi_file(self) -> None:
        """Pre-allocate all files in multi-file torrent"""
        for file_info in self.torrent.files:
            file_path = self._sanitize_path(file_info['full_path'])
            
            # Create parent directory if needed
            file_path.parent.mkdir(parents=True, exist_ok=True)
            
            # Pre-allocate file
            self._preallocate_file(file_path, file_info['length'])
    
    def _preallocate_file(self, file_path: Path, size: int) -> None:
        """
        Pre-allocate a file with the specified size.
        Uses direct write for efficiency.
        """
        if file_path.exists():
            # Check if file already exists and has correct size
            if file_path.stat().st_size == size:
                return
            # If different size, remove and recreate
            file_path.unlink()
        
        # Create pre-allocated file
        # Use 'wb+' for binary write and allow seek
        with open(file_path, 'wb+') as f:
            # Write zero byte at end to pre-allocate
            f.seek(size - 1)
            f.write(b'\x00')
            f.flush()
            os.fsync(f.fileno())  # Force write to disk
    
    def _create_piece_mapping(self) -> None:
        """
        Create mapping of each piece to corresponding files and offsets.
        A piece can span one or more files.
        """
        self._piece_mapping = []
        
        # Calculate accumulated offsets of files
        file_offsets = [0]  # Global offset of each file
        for file_info in self.torrent.files[:-1]:
            file_offsets.append(file_offsets[-1] + file_info['length'])
        
        for piece_index in range(self.num_pieces):
            piece_start = piece_index * self.piece_length
            piece_length = self._get_piece_length(piece_index)
            piece_end = piece_start + piece_length
            
            piece_mapping = []
            current_offset = piece_start
            
            while current_offset < piece_end:
                # Find file that contains this offset
                file_index = 0
                for i, file_offset in enumerate(file_offsets):
                    file_info = self.torrent.files[i]
                    file_end = file_offset + file_info['length']
                    
                    if file_offset <= current_offset < file_end:
                        file_index = i
                        break
                else:
                    # Offset is beyond last file (shouldn't happen)
                    break
                
                file_info = self.torrent.files[file_index]
                file_path = self._sanitize_path(file_info['full_path'])
                file_start = file_offsets[file_index]
                
                # Calculate how much of this piece is in this file
                offset_in_file = current_offset - file_start
                file_end = file_start + file_info['length']
                remaining_in_file = file_end - current_offset
                remaining_in_piece = piece_end - current_offset
                length = min(remaining_in_file, remaining_in_piece)
                
                piece_mapping.append((file_path, offset_in_file, length))
                current_offset += length
            
            self._piece_mapping.append(piece_mapping)
    
    def _get_piece_length(self, piece_index: int) -> int:
        """Return size of a specific piece (last one may be smaller)"""
        if piece_index == self.num_pieces - 1:
            # Last piece may be smaller
            remainder = self.torrent.total_length % self.piece_length
            return remainder if remainder > 0 else self.piece_length
        return self.piece_length
    
    def _get_file_handle(self, file_path: Path):
        """Get file handle (with cache)"""
        if file_path not in self._file_handles:
            self._file_handles[file_path] = open(file_path, 'r+b')
        return self._file_handles[file_path]
    
    def write_piece(self, piece_index: int, data: bytes) -> bool:
        """
        Write a piece to corresponding files.
        
        Args:
            piece_index: Piece index (0-based)
            data: Piece data
            
        Returns:
            True if write was successful
        """
        if piece_index < 0 or piece_index >= self.num_pieces:
            raise ValueError(f"Invalid piece index: {piece_index}")
        
        expected_length = self._get_piece_length(piece_index)
        if len(data) != expected_length:
            raise ValueError(f"Piece {piece_index} has wrong length: "
                           f"expected {expected_length}, got {len(data)}")
        
        # Verify piece hash before writing
        piece_hash = hashlib.sha1(data).digest()
        if piece_hash != self.torrent.piece_hashes[piece_index]:
            return False
        
        # Write data to corresponding files
        offset = 0
        for file_path, file_offset, length in self._piece_mapping[piece_index]:
            f = self._get_file_handle(file_path)
            f.seek(file_offset)
            f.write(data[offset:offset + length])
            f.flush()
            offset += length
        
        return True
    
    def read_piece(self, piece_index: int) -> bytes:
        """
        Read a piece from corresponding files.
        
        Args:
            piece_index: Piece index (0-based)
            
        Returns:
            Piece data
        """
        if piece_index < 0 or piece_index >= self.num_pieces:
            raise ValueError(f"Invalid piece index: {piece_index}")
        
        piece_length = self._get_piece_length(piece_index)
        data = bytearray(piece_length)
        offset = 0
        
        for file_path, file_offset, length in self._piece_mapping[piece_index]:
            f = self._get_file_handle(file_path)
            f.seek(file_offset)
            chunk = f.read(length)
            if len(chunk) != length:
                raise IOError(f"Failed to read piece {piece_index} from {file_path}")
            data[offset:offset + length] = chunk
            offset += length
        
        return bytes(data)
    
    def verify_piece(self, piece_index: int) -> bool:
        """
        Verify if a piece is correct by comparing its hash.
        
        Args:
            piece_index: Piece index (0-based)
            
        Returns:
            True if piece is correct
        """
        try:
            data = self.read_piece(piece_index)
            piece_hash = hashlib.sha1(data).digest()
            return piece_hash == self.torrent.piece_hashes[piece_index]
        except (IOError, ValueError):
            return False
    
    def close(self) -> None:
        """Close all open file handles"""
        for f in self._file_handles.values():
            f.close()
        self._file_handles.clear()
    
    def __enter__(self):
        """Context manager entry"""
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit"""
        self.close()
