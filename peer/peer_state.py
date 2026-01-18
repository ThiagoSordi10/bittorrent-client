import time
from typing import Set, Dict, Optional
from collections import deque


class PeerState:
    """
    Manages state of a peer during connection.
    Maintains information about choking, interested, bitfield, requests, etc.
    """
    
    def __init__(self, peer_id: Optional[bytes] = None):
        """
        Initialize peer state.
        
        Args:
            peer_id: Peer ID (optional, can be None if unknown)
        """
        self.peer_id = peer_id
        
        # Choking state
        self.am_choked = True      # I am being choked by peer
        self.peer_choked = True    # Peer is choked by me
        
        # Interest state
        self.am_interested = False  # I am interested in peer
        self.peer_interested = False  # Peer is interested in me
        
        # Peer bitfield (which pieces it has)
        self.bitfield: Optional[bytes] = None
        self.have_pieces: Set[int] = set()
        
        # Pending requests (in flight)
        self.pending_requests: Dict[tuple, float] = {}
        # Format: {(piece_index, block_offset, block_length): timestamp}
        
        # Statistics
        self.bytes_downloaded = 0
        self.bytes_uploaded = 0
        self.last_message_time = time.time()
        self.connected_at = time.time()
        
        # Penalties and timeouts
        self.failed_requests = 0
        self.consecutive_timeouts = 0
        self.last_keepalive = time.time()
        
        # Speed history (for calculating rate)
        self.download_speeds = deque(maxlen=10)  # Last 10 measurements
        self.upload_speeds = deque(maxlen=10)
    
    def set_bitfield(self, bitfield: bytes, num_pieces: int) -> None:
        """
        Set peer bitfield.
        
        Args:
            bitfield: Bitfield bytes
            num_pieces: Total number of pieces
        """
        self.bitfield = bitfield
        self.have_pieces.clear()
        
        for byte_idx, byte_val in enumerate(bitfield):
            for bit_idx in range(8):
                piece_idx = byte_idx * 8 + bit_idx
                if piece_idx >= num_pieces:
                    break
                if byte_val & (1 << (7 - bit_idx)):
                    self.have_pieces.add(piece_idx)
    
    def add_have(self, piece_index: int) -> None:
        """Add a piece to the set of pieces the peer has"""
        self.have_pieces.add(piece_index)
    
    def has_piece(self, piece_index: int) -> bool:
        """Check if peer has a specific piece"""
        return piece_index in self.have_pieces
    
    def add_request(self, piece_index: int, block_offset: int, block_length: int) -> None:
        """Add a pending request"""
        key = (piece_index, block_offset, block_length)
        self.pending_requests[key] = time.time()
    
    def remove_request(self, piece_index: int, block_offset: int, block_length: int) -> bool:
        """
        Remove a pending request (when received or cancelled).
        
        Returns:
            True if request existed
        """
        key = (piece_index, block_offset, block_length)
        if key in self.pending_requests:
            del self.pending_requests[key]
            return True
        return False
    
    def get_pending_requests(self) -> Dict[tuple, float]:
        """Return all pending requests with their timestamps"""
        return self.pending_requests.copy()
    
    def count_pending_requests(self) -> int:
        """Return number of pending requests"""
        return len(self.pending_requests)
    
    def update_download_speed(self, bytes_count: int, elapsed: float) -> None:
        """Update download speed"""
        if elapsed > 0:
            speed = bytes_count / elapsed
            self.download_speeds.append(speed)
            self.bytes_downloaded += bytes_count
    
    def update_upload_speed(self, bytes_count: int, elapsed: float) -> None:
        """Update upload speed"""
        if elapsed > 0:
            speed = bytes_count / elapsed
            self.upload_speeds.append(speed)
            self.bytes_uploaded += bytes_count
    
    def get_avg_download_speed(self) -> float:
        """Return average download speed (bytes/s)"""
        if not self.download_speeds:
            return 0.0
        return sum(self.download_speeds) / len(self.download_speeds)
    
    def get_avg_upload_speed(self) -> float:
        """Return average upload speed (bytes/s)"""
        if not self.upload_speeds:
            return 0.0
        return sum(self.upload_speeds) / len(self.upload_speeds)
    
    def record_timeout(self) -> None:
        """Record a timeout"""
        self.consecutive_timeouts += 1
        self.failed_requests += 1
    
    def record_success(self) -> None:
        """Record success (resets consecutive timeouts)"""
        self.consecutive_timeouts = 0
    
    def update_keepalive(self) -> None:
        """Update last keep-alive timestamp"""
        self.last_keepalive = time.time()
    
    def is_stale(self, timeout: float = 120.0) -> bool:
        """
        Check if connection is stale (no messages for a long time).
        
        Args:
            timeout: Time in seconds to consider stale
        """
        return (time.time() - self.last_keepalive) > timeout
    
    def get_connection_time(self) -> float:
        """Return connection time in seconds"""
        return time.time() - self.connected_at
    
    def __repr__(self) -> str:
        """String representation of state"""
        peer_id_str = self.peer_id.hex()[:8] if self.peer_id else "unknown"
        return (f"PeerState(id={peer_id_str}, "
                f"choked={self.am_choked}, "
                f"interested={self.am_interested}, "
                f"pieces={len(self.have_pieces)}, "
                f"pending={self.count_pending_requests()})")
