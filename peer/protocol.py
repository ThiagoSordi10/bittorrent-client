import struct
from enum import IntEnum
from typing import Optional, Tuple


class MessageType(IntEnum):
    """BitTorrent protocol message types"""
    CHOKE = 0
    UNCHOKE = 1
    INTERESTED = 2
    NOT_INTERESTED = 3
    HAVE = 4
    BITFIELD = 5
    REQUEST = 6
    PIECE = 7
    CANCEL = 8
    PORT = 9
    # Keep-alive messages have no ID (length prefix = 0)


class PeerProtocol:
    """Encode/decode BitTorrent protocol messages"""
    
    @staticmethod
    def encode_handshake(info_hash: bytes, peer_id: bytes) -> bytes:
        """
        Encode handshake message.
        
        Format: <pstrlen><pstr><reserved><info_hash><peer_id>
        """
        protocol = b'BitTorrent protocol'
        pstrlen = len(protocol)
        reserved = b'\x00' * 8
        
        return struct.pack(f'B{pstrlen}s8s20s20s',
                          pstrlen, protocol, reserved, info_hash, peer_id)
    
    @staticmethod
    def decode_handshake(data: bytes) -> Optional[Tuple[bytes, bytes]]:
        """
        Decode handshake message.
        
        Returns:
            Tuple (info_hash, peer_id) or None if invalid
        """
        if len(data) < 68:  # Minimum handshake size
            return None
        
        try:
            pstrlen = data[0]
            if pstrlen != 19:  # Length of 'BitTorrent protocol'
                return None
            
            protocol = data[1:20]
            if protocol != b'BitTorrent protocol':
                return None
            
            reserved = data[20:28]
            info_hash = data[28:48]
            peer_id = data[48:68]
            
            return (info_hash, peer_id)
        except (struct.error, IndexError):
            return None
    
    @staticmethod
    def encode_message(msg_type: MessageType, payload: bytes = b'') -> bytes:
        """
        Encode a protocol message.
        
        Format: <length prefix><message id><payload>
        """
        length = 1 + len(payload)  # 1 byte for message id + payload
        return struct.pack('>IB', length, msg_type) + payload
    
    @staticmethod
    def encode_keepalive() -> bytes:
        """Encode keep-alive message (only length prefix = 0)"""
        return struct.pack('>I', 0)
    
    @staticmethod
    def decode_message(data: bytes) -> Optional[Tuple[Optional[MessageType], bytes]]:
        """
        Decode a protocol message.
        
        Returns:
            Tuple (message_type, payload) or (None, b'') for keep-alive
        """
        if len(data) < 4:
            return None
        
        length = struct.unpack('>I', data[:4])[0]
        
        if length == 0:
            # Keep-alive
            return (None, b'')
        
        if len(data) < 4 + length:
            # Incomplete message
            return None
        
        if length == 1:
            # Message without payload (choke, unchoke, interested, not interested)
            return (MessageType(data[4]), b'')
        
        msg_type = MessageType(data[4])
        payload = data[5:5 + length - 1]
        
        return (msg_type, payload)
    
    @staticmethod
    def encode_have(piece_index: int) -> bytes:
        """Encode HAVE message"""
        payload = struct.pack('>I', piece_index)
        return PeerProtocol.encode_message(MessageType.HAVE, payload)
    
    @staticmethod
    def decode_have(payload: bytes) -> Optional[int]:
        """Decode HAVE message"""
        if len(payload) != 4:
            return None
        return struct.unpack('>I', payload)[0]
    
    @staticmethod
    def encode_bitfield(bitfield: bytes) -> bytes:
        """Encode BITFIELD message"""
        return PeerProtocol.encode_message(MessageType.BITFIELD, bitfield)
    
    @staticmethod
    def decode_bitfield(payload: bytes) -> bytes:
        """Decode BITFIELD message"""
        return payload
    
    @staticmethod
    def encode_request(piece_index: int, block_offset: int, block_length: int) -> bytes:
        """
        Encode REQUEST message.
        
        Args:
            piece_index: Piece index
            block_offset: Block offset within piece (multiple of 16KB)
            block_length: Block size (usually 16KB)
        """
        payload = struct.pack('>III', piece_index, block_offset, block_length)
        return PeerProtocol.encode_message(MessageType.REQUEST, payload)
    
    @staticmethod
    def decode_request(payload: bytes) -> Optional[Tuple[int, int, int]]:
        """Decode REQUEST message"""
        if len(payload) != 12:
            return None
        return struct.unpack('>III', payload)
    
    @staticmethod
    def encode_piece(piece_index: int, block_offset: int, block_data: bytes) -> bytes:
        """Encode PIECE message"""
        payload = struct.pack('>II', piece_index, block_offset) + block_data
        return PeerProtocol.encode_message(MessageType.PIECE, payload)
    
    @staticmethod
    def decode_piece(payload: bytes) -> Optional[Tuple[int, int, bytes]]:
        """Decode PIECE message"""
        if len(payload) < 8:
            return None
        piece_index, block_offset = struct.unpack('>II', payload[:8])
        block_data = payload[8:]
        return (piece_index, block_offset, block_data)
    
    @staticmethod
    def encode_cancel(piece_index: int, block_offset: int, block_length: int) -> bytes:
        """Encode CANCEL message"""
        payload = struct.pack('>III', piece_index, block_offset, block_length)
        return PeerProtocol.encode_message(MessageType.CANCEL, payload)
    
    @staticmethod
    def decode_cancel(payload: bytes) -> Optional[Tuple[int, int, int]]:
        """Decode CANCEL message"""
        if len(payload) != 12:
            return None
        return struct.unpack('>III', payload)
    
    @staticmethod
    def encode_port(listen_port: int) -> bytes:
        """Encode PORT message (DHT)"""
        payload = struct.pack('>H', listen_port)
        return PeerProtocol.encode_message(MessageType.PORT, payload)
    
    @staticmethod
    def decode_port(payload: bytes) -> Optional[int]:
        """Decode PORT message"""
        if len(payload) != 2:
            return None
        return struct.unpack('>H', payload)[0]
