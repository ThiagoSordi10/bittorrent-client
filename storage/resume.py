import json
import logging
from pathlib import Path
from typing import Set, Optional, Dict, Any
from metainfo.torrent import Torrent

logger = logging.getLogger(__name__)


class ResumeData:
    """
    Manages download progress checkpoint.
    Saves which pieces have been downloaded to allow resuming downloads.
    """
    
    def __init__(self, torrent: Torrent, resume_file: Optional[str] = None):
        """
        Initialize resume data manager.
        
        Args:
            torrent: Torrent instance
            resume_file: Resume file path (default: based on infohash)
        """
        self.torrent = torrent
        self.num_pieces = torrent.num_pieces
        
        if resume_file is None:
            # Create filename based on infohash
            resume_file = f".resume_{torrent.infohash_hex_string}.json"
        
        self.resume_file = Path(resume_file)
        self.completed_pieces: Set[int] = set()
        
        # Load existing data if file exists
        if self.resume_file.exists():
            self.load()
    
    def load(self) -> bool:
        """
        Load resume data from file.
        
        Returns:
            True if loaded successfully
        """
        try:
            with open(self.resume_file, 'r') as f:
                data = json.load(f)
            
            # Validate infohash
            if data.get('infohash') != self.torrent.infohash_hex_string:
                logger.warning("Resume file infohash mismatch. Ignoring resume data.")
                return False
            
            # Validate number of pieces
            if data.get('num_pieces') != self.num_pieces:
                logger.warning("Resume file piece count mismatch. Ignoring resume data.")
                return False
            
            # Load completed pieces
            self.completed_pieces = set(data.get('completed_pieces', []))
            
            # Validate indices
            self.completed_pieces = {
                idx for idx in self.completed_pieces 
                if 0 <= idx < self.num_pieces
            }
            
            return True
            
        except (json.JSONDecodeError, KeyError, IOError) as e:
            logger.debug(f"Error loading resume data: {e}")
            return False
    
    def save(self) -> bool:
        """
        Save resume data to file.
        
        Returns:
            True if saved successfully
        """
        try:
            data = {
                'infohash': self.torrent.infohash_hex_string,
                'num_pieces': self.num_pieces,
                'completed_pieces': sorted(list(self.completed_pieces)),
                'total_length': self.torrent.total_length,
                'piece_length': self.torrent.piece_length,
            }
            
            # Create directory if it doesn't exist
            self.resume_file.parent.mkdir(parents=True, exist_ok=True)
            
            # Save to temporary file first (atomic write)
            temp_file = self.resume_file.with_suffix('.tmp')
            with open(temp_file, 'w') as f:
                json.dump(data, f, indent=2)
            
            # Move temporary file to final location
            temp_file.replace(self.resume_file)
            
            return True
            
        except (IOError, OSError) as e:
            logger.error(f"Error saving resume data: {e}")
            return False
    
    def mark_piece_complete(self, piece_index: int) -> None:
        """Mark a piece as complete"""
        if 0 <= piece_index < self.num_pieces:
            self.completed_pieces.add(piece_index)
    
    def mark_piece_incomplete(self, piece_index: int) -> None:
        """Mark a piece as incomplete"""
        self.completed_pieces.discard(piece_index)
    
    def is_piece_complete(self, piece_index: int) -> bool:
        """Check if a piece is complete"""
        return piece_index in self.completed_pieces
    
    def get_progress(self) -> Dict[str, Any]:
        """
        Return progress information.
        
        Returns:
            Dictionary with progress information
        """
        completed = len(self.completed_pieces)
        total = self.num_pieces
        percentage = (completed / total * 100) if total > 0 else 0.0
        
        downloaded_bytes = completed * self.torrent.piece_length
        if completed == total and total > 0:
            # Last piece may be smaller
            last_piece_size = self.torrent.total_length % self.torrent.piece_length
            if last_piece_size > 0:
                downloaded_bytes -= (self.torrent.piece_length - last_piece_size)
        
        return {
            'completed_pieces': completed,
            'total_pieces': total,
            'percentage': percentage,
            'downloaded_bytes': downloaded_bytes,
            'total_bytes': self.torrent.total_length,
            'remaining_pieces': sorted(set(range(total)) - self.completed_pieces)
        }
    
    def get_incomplete_pieces(self) -> Set[int]:
        """Return set of incomplete pieces"""
        return set(range(self.num_pieces)) - self.completed_pieces
    
    def clear(self) -> None:
        """Clear all resume data"""
        self.completed_pieces.clear()
        if self.resume_file.exists():
            self.resume_file.unlink()
    
    def __repr__(self) -> str:
        progress = self.get_progress()
        return (f"ResumeData(completed={progress['completed_pieces']}/"
                f"{progress['total_pieces']}, "
                f"{progress['percentage']:.1f}%)")
