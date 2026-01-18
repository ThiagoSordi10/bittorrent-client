import hashlib
import asyncio
import logging
from typing import Dict, Set, Optional, Callable, Any
from enum import Enum
from .block import Block
from .picker import PiecePicker
from storage import DiskStorage, ResumeData

logger = logging.getLogger(__name__)


class PieceState(Enum):
    """Possible states of a piece"""
    MISSING = "missing"      # Not downloaded
    IN_PROGRESS = "in_progress"  # Being downloaded
    COMPLETE = "complete"    # Downloaded and validated
    INVALID = "invalid"      # Downloaded but hash invalid


class PieceManager:
    """
    Manages pieces and blocks during download.
    "Source of truth" for what needs to be downloaded.
    Validates hash when piece is complete and writes to storage.
    """
    
    def __init__(self,
                 torrent,
                 storage: DiskStorage,
                 resume: ResumeData,
                 on_piece_complete: Optional[Callable[[int], None]] = None):
        """
        Initialize piece manager.
        
        Args:
            torrent: Torrent instance
            storage: DiskStorage instance
            resume: ResumeData instance
            on_piece_complete: Callback when piece is completed
        """
        self.torrent = torrent
        self.storage = storage
        self.resume = resume
        self.on_piece_complete = on_piece_complete
        
        self.num_pieces = torrent.num_pieces
        self.piece_length = torrent.piece_length
        
        # Piece picker
        self.picker = PiecePicker(
            self.num_pieces,
            self.piece_length,
            torrent.total_length
        )
        
        # State of each piece
        self.piece_states: Dict[int, PieceState] = {
            i: PieceState.MISSING for i in range(self.num_pieces)
        }
        
        # Buffers for pieces in progress
        # Format: {piece_index: bytearray}
        self.piece_buffers: Dict[int, bytearray] = {}
        
        # Locks for thread-safe buffer access
        self.buffer_locks: Dict[int, asyncio.Lock] = {
            i: asyncio.Lock() for i in range(self.num_pieces)
        }
        
        # Initialize with already completed pieces from resume
        self._initialize_from_resume()
    
    def _initialize_from_resume(self) -> None:
        """Initialize state with already completed pieces from resume"""
        for piece_index in range(self.num_pieces):
            if self.resume.is_piece_complete(piece_index):
                # Verify piece is still correct on disk
                if self.storage.verify_piece(piece_index):
                    self.piece_states[piece_index] = PieceState.COMPLETE
                    self.picker.mark_piece_complete(piece_index)
                else:
                    # Piece corrupted, mark for re-download
                    self.resume.mark_piece_incomplete(piece_index)
                    self.piece_states[piece_index] = PieceState.MISSING
    
    def get_piece_state(self, piece_index: int) -> PieceState:
        """Return state of a piece"""
        return self.piece_states.get(piece_index, PieceState.MISSING)
    
    def get_next_block(self, available_pieces: Set[int]) -> Optional[Block]:
        """
        Return next block to download.
        
        Args:
            available_pieces: Pieces available from peer
        
        Returns:
            Block to download or None
        """
        # Filter only pieces that are not complete
        incomplete_pieces = {
            p for p in available_pieces
            if self.piece_states.get(p) != PieceState.COMPLETE
        }
        
        return self.picker.get_next_block(incomplete_pieces)
    
    async def handle_block_received(self, piece_index: int, block_offset: int, block_data: bytes) -> bool:
        """
        Process a received block.
        
        Args:
            piece_index: Piece index
            block_offset: Block offset within piece
            block_data: Block data
        
        Returns:
            True if block was processed successfully
        """
        if piece_index < 0 or piece_index >= self.num_pieces:
            return False
        
        # Create Block object
        block = Block(piece_index, block_offset, len(block_data))
        
        # Verify block is valid
        piece_len = self._get_piece_length(piece_index)
        if block_offset + len(block_data) > piece_len:
            # Block out of bounds
            self.picker.mark_block_failed(block)
            return False
        
        # Acquire buffer lock
        async with self.buffer_locks[piece_index]:
            # Initialize buffer if needed
            if piece_index not in self.piece_buffers:
                self.piece_buffers[piece_index] = bytearray(piece_len)
                self.piece_states[piece_index] = PieceState.IN_PROGRESS
            
            # Write block to buffer
            buffer = self.piece_buffers[piece_index]
            buffer[block_offset:block_offset + len(block_data)] = block_data
            
            # Mark block as received
            self.picker.mark_block_received(block)
            
            # Check if piece is complete
            if self._is_piece_complete(piece_index):
                # Validate and save piece
                return await self._finalize_piece(piece_index)
        
        return True
    
    def _is_piece_complete(self, piece_index: int) -> bool:
        """Check if all blocks of a piece have been received"""
        if piece_index not in self.piece_buffers:
            return False
        
        # Check if there are pending blocks
        if piece_index in self.picker.pending_blocks:
            pending = self.picker.pending_blocks[piece_index]
            # Remove blocks that are in flight (may be arriving)
            pending = pending - self.picker.in_flight_blocks
            if len(pending) > 0:
                return False
        
        return True
    
    async def _finalize_piece(self, piece_index: int) -> bool:
        """
        Finalize a piece: validate hash and write to storage.
        
        Returns:
            True if piece was validated and saved successfully
        """
        if piece_index not in self.piece_buffers:
            return False
        
        buffer = self.piece_buffers[piece_index]
        piece_data = bytes(buffer)
        
        # Validate hash
        piece_hash = hashlib.sha1(piece_data).digest()
        expected_hash = self.torrent.piece_hashes[piece_index]
        
        if piece_hash != expected_hash:
            # Invalid hash - discard and re-queue
            logger.warning(f"Piece {piece_index} hash mismatch. Discarding and re-queuing.")
            await self._discard_piece(piece_index)
            return False
        
        # Valid hash - write to storage
        try:
            success = self.storage.write_piece(piece_index, piece_data)
            
            if success:
                # Mark as complete
                self.piece_states[piece_index] = PieceState.COMPLETE
                self.picker.mark_piece_complete(piece_index)
                self.resume.mark_piece_complete(piece_index)
                self.resume.save()
                
                # Clear buffer
                del self.piece_buffers[piece_index]
                
                # Call callback
                if self.on_piece_complete:
                    self.on_piece_complete(piece_index)
                
                return True
            else:
                # Failed to write
                await self._discard_piece(piece_index)
                return False
                
        except Exception as e:
            logger.error(f"Error writing piece {piece_index}: {e}")
            await self._discard_piece(piece_index)
            return False
    
    async def _discard_piece(self, piece_index: int) -> None:
        """Discard a piece and re-queue it"""
        # Clear buffer
        if piece_index in self.piece_buffers:
            del self.piece_buffers[piece_index]
        
        # Mark as missing
        self.piece_states[piece_index] = PieceState.MISSING
        
        # Re-initialize pending blocks
        self.picker.mark_piece_incomplete(piece_index)
        self.picker._initialize_piece_blocks(piece_index)
    
    def _get_piece_length(self, piece_index: int) -> int:
        """Return size of a piece"""
        if piece_index == self.num_pieces - 1:
            remainder = self.torrent.total_length % self.piece_length
            return remainder if remainder > 0 else self.piece_length
        return self.piece_length
    
    def update_peer_availability(self, peer_pieces: Set[int]) -> None:
        """
        Update piece availability based on what a peer has.
        
        Args:
            peer_pieces: Set of pieces the peer has
        """
        for piece_index in peer_pieces:
            if 0 <= piece_index < self.num_pieces:
                self.picker.update_piece_availability(piece_index, 1)
    
    def get_missing_pieces(self) -> Set[int]:
        """Return set of pieces that need to be downloaded"""
        return {
            idx for idx, state in self.piece_states.items()
            if state != PieceState.COMPLETE
        }
    
    def get_in_progress_pieces(self) -> Set[int]:
        """Return set of pieces in progress"""
        return {
            idx for idx, state in self.piece_states.items()
            if state == PieceState.IN_PROGRESS
        }
    
    def get_complete_pieces(self) -> Set[int]:
        """Return set of complete pieces"""
        return {
            idx for idx, state in self.piece_states.items()
            if state == PieceState.COMPLETE
        }
    
    def is_download_complete(self) -> bool:
        """Check if download is complete"""
        return len(self.get_complete_pieces()) == self.num_pieces
    
    def get_progress(self) -> Dict[str, Any]:
        """Return progress information"""
        picker_progress = self.picker.get_progress()
        
        return {
            'completed_pieces': len(self.get_complete_pieces()),
            'in_progress_pieces': len(self.get_in_progress_pieces()),
            'missing_pieces': len(self.get_missing_pieces()),
            'total_pieces': self.num_pieces,
            'completion_percentage': (len(self.get_complete_pieces()) / self.num_pieces * 100) if self.num_pieces > 0 else 0.0,
            **picker_progress
        }
    
    def __repr__(self) -> str:
        progress = self.get_progress()
        return (f"PieceManager(completed={progress['completed_pieces']}/"
                f"{progress['total_pieces']}, "
                f"{progress['completion_percentage']:.1f}%)")
