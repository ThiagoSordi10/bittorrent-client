from dataclasses import dataclass


@dataclass(frozen=True)
class Block:
    """
    Represents a data block within a piece.
    Blocks are transfer units (typically 16KB).
    """
    piece_index: int
    offset: int  # Offset within piece (multiple of block_size)
    length: int  # Block size
    
    def __post_init__(self):
        """Validation after creation"""
        if self.piece_index < 0:
            raise ValueError("piece_index must be non-negative")
        if self.offset < 0:
            raise ValueError("offset must be non-negative")
        if self.length <= 0:
            raise ValueError("length must be positive")
    
    def __hash__(self) -> int:
        """Allow Block to be used as dictionary key"""
        return hash((self.piece_index, self.offset, self.length))
    
    def __repr__(self) -> str:
        return f"Block(piece={self.piece_index}, offset={self.offset}, length={self.length})"
    
    @property
    def end_offset(self) -> int:
        """End offset of block (exclusive)"""
        return self.offset + self.length
