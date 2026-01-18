import random
from typing import Set, List, Optional, Dict, Any
from collections import defaultdict
from .block import Block


class PiecePicker:
    """
    Piece selection strategy for download.
    Implements rarest-first, initial random, and endgame mode.
    """
    
    # Default block size (16KB)
    BLOCK_SIZE = 16 * 1024
    
    def __init__(self, num_pieces: int, piece_length: int, total_length: int):
        """
        Initialize the picker.
        
        Args:
            num_pieces: Total number of pieces
            piece_length: Size of each piece
            total_length: Total torrent size
        """
        self.num_pieces = num_pieces
        self.piece_length = piece_length
        self.total_length = total_length
        
        # Counter of how many peers have each piece
        self.piece_availability: Dict[int, int] = defaultdict(int)
        
        # Pieces that have been downloaded
        self.completed_pieces: Set[int] = set()
        
        # Pieces in progress (with at least one block downloaded)
        self.in_progress_pieces: Set[int] = set()
        
        # Pending blocks per piece
        self.pending_blocks: Dict[int, Set[Block]] = {}
        
        # Blocks in flight (being downloaded)
        self.in_flight_blocks: Set[Block] = set()
        
        # Endgame mode (when almost everything is downloaded)
        self.endgame_threshold = 0.95  # 95% complete
        self.endgame_mode = False
    
    def update_piece_availability(self, piece_index: int, count: int = 1) -> None:
        """Update availability of a piece"""
        if 0 <= piece_index < self.num_pieces:
            self.piece_availability[piece_index] += count
    
    def mark_piece_complete(self, piece_index: int) -> None:
        """Mark a piece as complete"""
        self.completed_pieces.add(piece_index)
        self.in_progress_pieces.discard(piece_index)
        if piece_index in self.pending_blocks:
            del self.pending_blocks[piece_index]
        
        # Remove in-flight blocks from this piece
        self.in_flight_blocks = {
            b for b in self.in_flight_blocks 
            if b.piece_index != piece_index
        }
        
        # Update endgame mode
        self._update_endgame_mode()
    
    def mark_piece_incomplete(self, piece_index: int) -> None:
        """Mark a piece as incomplete (for re-downloading)"""
        self.completed_pieces.discard(piece_index)
        self.in_progress_pieces.discard(piece_index)
        
        # Recreate pending blocks
        self._initialize_piece_blocks(piece_index)
        
        # Remove in-flight blocks
        self.in_flight_blocks = {
            b for b in self.in_flight_blocks 
            if b.piece_index != piece_index
        }
    
    def _initialize_piece_blocks(self, piece_index: int) -> None:
        """Initialize list of pending blocks for a piece"""
        if piece_index in self.completed_pieces:
            return
        
        piece_len = self._get_piece_length(piece_index)
        blocks = set()
        
        offset = 0
        while offset < piece_len:
            block_len = min(self.BLOCK_SIZE, piece_len - offset)
            block = Block(piece_index, offset, block_len)
            blocks.add(block)
            offset += self.BLOCK_SIZE
        
        self.pending_blocks[piece_index] = blocks
    
    def _get_piece_length(self, piece_index: int) -> int:
        """Return size of a piece (last one may be smaller)"""
        if piece_index == self.num_pieces - 1:
            remainder = self.total_length % self.piece_length
            return remainder if remainder > 0 else self.piece_length
        return self.piece_length
    
    def get_next_block(self, available_pieces: Set[int]) -> Optional[Block]:
        """
        Return next block to download.
        
        Args:
            available_pieces: Set of pieces available from peer
        
        Returns:
            Block to download or None if none available
        """
        # Filter only available and incomplete pieces
        candidate_pieces = available_pieces - self.completed_pieces
        
        if not candidate_pieces:
            return None
        
        # Endgame mode: download any pending block from any peer
        if self.endgame_mode:
            return self._pick_endgame_block(candidate_pieces)
        
        # Choose piece using rarest-first
        piece_index = self._pick_piece(candidate_pieces)
        if piece_index is None:
            return None
        
        # Choose block from piece
        return self._pick_block_from_piece(piece_index)
    
    def _pick_piece(self, candidate_pieces: Set[int]) -> Optional[int]:
        """
        Choose piece using rarest-first strategy.
        If multiple pieces have same rarity, choose randomly.
        """
        if not candidate_pieces:
            return None
        
        # Filter pieces that are not in progress or have pending blocks
        pieces_with_blocks = {
            p for p in candidate_pieces
            if p in self.pending_blocks and len(self.pending_blocks[p]) > 0
        }
        
        if not pieces_with_blocks:
            # Initialize blocks for pieces that don't have them
            for piece_idx in candidate_pieces:
                if piece_idx not in self.pending_blocks:
                    self._initialize_piece_blocks(piece_idx)
            pieces_with_blocks = candidate_pieces
        
        # Calculate rarity (lower availability = rarer)
        piece_rarity = {
            p: self.piece_availability.get(p, 0)
            for p in pieces_with_blocks
        }
        
        if not piece_rarity:
            return None
        
        # Find minimum availability (rarest)
        min_availability = min(piece_rarity.values())
        
        # Filter pieces with minimum availability
        rarest_pieces = [
            p for p, avail in piece_rarity.items()
            if avail == min_availability
        ]
        
        # Choose randomly among rarest
        return random.choice(rarest_pieces)
    
    def _pick_block_from_piece(self, piece_index: int) -> Optional[Block]:
        """Choose a pending block from a piece"""
        if piece_index not in self.pending_blocks:
            self._initialize_piece_blocks(piece_index)
        
        pending = self.pending_blocks[piece_index]
        
        # Remove blocks that are already in flight
        available = pending - self.in_flight_blocks
        
        if not available:
            return None
        
        # Choose block randomly
        block = random.choice(list(available))
        
        # Mark as in flight
        self.in_flight_blocks.add(block)
        self.in_progress_pieces.add(piece_index)
        
        return block
    
    def _pick_endgame_block(self, available_pieces: Set[int]) -> Optional[Block]:
        """
        Endgame mode: download any pending block from any peer.
        This prevents blocks from getting stuck on slow peers.
        """
        # Collect all pending blocks from available pieces
        all_pending = []
        for piece_idx in available_pieces:
            if piece_idx in self.pending_blocks:
                pending = self.pending_blocks[piece_idx] - self.in_flight_blocks
                all_pending.extend(pending)
        
        if not all_pending:
            return None
        
        # Choose randomly
        block = random.choice(all_pending)
        self.in_flight_blocks.add(block)
        self.in_progress_pieces.add(block.piece_index)
        
        return block
    
    def mark_block_received(self, block: Block) -> None:
        """Mark a block as received (remove from in-flight and pending)"""
        self.in_flight_blocks.discard(block)
        
        if block.piece_index in self.pending_blocks:
            self.pending_blocks[block.piece_index].discard(block)
    
    def mark_block_failed(self, block: Block) -> None:
        """Mark a block as failed (return to pending)"""
        self.in_flight_blocks.discard(block)
        # Block is already in pending_blocks, no need to add back
    
    def _update_endgame_mode(self) -> None:
        """Update endgame mode based on progress"""
        if self.num_pieces == 0:
            return
        
        completed_ratio = len(self.completed_pieces) / self.num_pieces
        self.endgame_mode = completed_ratio >= self.endgame_threshold
    
    def get_progress(self) -> Dict[str, Any]:
        """Return progress information"""
        return {
            'completed_pieces': len(self.completed_pieces),
            'in_progress_pieces': len(self.in_progress_pieces),
            'total_pieces': self.num_pieces,
            'pending_blocks': sum(len(blocks) for blocks in self.pending_blocks.values()),
            'in_flight_blocks': len(self.in_flight_blocks),
            'endgame_mode': self.endgame_mode,
        }
