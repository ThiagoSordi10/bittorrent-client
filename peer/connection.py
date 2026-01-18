import asyncio
import struct
import time
import logging
from typing import Optional, Callable
from .protocol import PeerProtocol, MessageType
from .peer_state import PeerState

logger = logging.getLogger(__name__)


class PeerConnection:
    """
    Manages TCP connection with a BitTorrent peer.
    Uses asyncio for asynchronous operations.
    """
    
    # Default block size (16KB)
    BLOCK_SIZE = 16 * 1024
    
    # Timeouts
    HANDSHAKE_TIMEOUT = 20.0  # Increased to give more time (some peers are slow)
    MESSAGE_TIMEOUT = 30.0
    KEEPALIVE_INTERVAL = 120.0
    
    def __init__(self, 
                 host: str, 
                 port: int,
                 info_hash: bytes,
                 peer_id: bytes,
                 num_pieces: int,
                 on_piece_received: Optional[Callable[[int, int, bytes], None]] = None,
                 on_peer_state_changed: Optional[Callable[[PeerState], None]] = None):
        """
        Initialize peer connection.
        
        Args:
            host: Peer IP
            port: Peer port
            info_hash: Torrent info hash
            peer_id: This client's ID
            num_pieces: Total number of pieces
            on_piece_received: Callback when a piece block is received
            on_peer_state_changed: Callback when peer state changes
        """
        self.host = host
        self.port = port
        self.info_hash = info_hash
        self.peer_id = peer_id
        self.num_pieces = num_pieces
        
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self.state = PeerState()
        
        self.on_piece_received = on_piece_received
        self.on_peer_state_changed = on_peer_state_changed
        
        self._connected = False
        self._handshake_done = False
        self._keepalive_task: Optional[asyncio.Task] = None
        self._message_reader_task: Optional[asyncio.Task] = None
    
    async def connect(self) -> bool:
        """
        Connect to peer and perform handshake.
        
        Returns:
            True if connection and handshake were successful
        """
        try:
            # Connect TCP
            self.reader, self.writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port),
                timeout=self.HANDSHAKE_TIMEOUT
            )
            
            # Send handshake
            handshake = PeerProtocol.encode_handshake(self.info_hash, self.peer_id)
            self.writer.write(handshake)
            await self.writer.drain()
            
            # Receive handshake
            handshake_data = await asyncio.wait_for(
                self.reader.read(68),
                timeout=self.HANDSHAKE_TIMEOUT
            )
            
            if len(handshake_data) != 68:
                logger.debug(f"Invalid handshake length: {len(handshake_data)} (expected 68)")
                await self.close()
                return False
            
            # Decode handshake
            result = PeerProtocol.decode_handshake(handshake_data)
            if result is None:
                logger.debug("Failed to decode handshake")
                await self.close()
                return False
            
            peer_info_hash, peer_peer_id = result
            
            # Verify info_hash
            if peer_info_hash != self.info_hash:
                logger.debug("Info hash mismatch")
                await self.close()
                return False
            
            self.state.peer_id = peer_peer_id
            self._handshake_done = True
            self._connected = True
            
            # Start keep-alive and message reading tasks
            self._keepalive_task = asyncio.create_task(self._keepalive_loop())
            self._message_reader_task = asyncio.create_task(self._message_reader_loop())
            
            return True
            
        except asyncio.TimeoutError:
            logger.debug(f"Timeout connecting to {self.host}:{self.port}")
            await self.close()
            return False
        except (OSError, ConnectionError, Exception) as e:
            logger.debug(f"Error connecting to {self.host}:{self.port}: {e}")
            await self.close()
            return False
    
    async def _keepalive_loop(self) -> None:
        """Loop that sends keep-alive periodically"""
        while self._connected:
            try:
                await asyncio.sleep(self.KEEPALIVE_INTERVAL)
                if self._connected:
                    await self.send_keepalive()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.debug(f"Error in keepalive loop: {e}")
                break
    
    async def _message_reader_loop(self) -> None:
        """Loop that reads messages from peer"""
        buffer = b''
        
        while self._connected:
            try:
                # Read data
                data = await asyncio.wait_for(
                    self.reader.read(4096),
                    timeout=self.MESSAGE_TIMEOUT
                )
                
                if not data:
                    # Connection closed
                    break
                
                buffer += data
                self.state.update_keepalive()
                self.state.last_message_time = time.time()
                
                # Process complete messages
                while len(buffer) >= 4:
                    # Read length prefix
                    length = struct.unpack('>I', buffer[:4])[0]
                    
                    # Validate message size (prevent buffer overflow)
                    MAX_MESSAGE_SIZE = 2 * 1024 * 1024  # 2MB max
                    if length > MAX_MESSAGE_SIZE:
                        logger.warning(f"Message too large: {length} bytes, closing connection")
                        break
                    
                    if length == 0:
                        # Keep-alive
                        buffer = buffer[4:]
                        continue
                    
                    total_length = 4 + length
                    if len(buffer) < total_length:
                        # Incomplete message, wait for more data
                        break
                    
                    # Extract complete message
                    message_data = buffer[:total_length]
                    buffer = buffer[total_length:]
                    
                    # Process message
                    await self._handle_message(message_data)
                    
            except asyncio.TimeoutError:
                # Timeout - check if connection is stale
                if self.state.is_stale():
                    logger.debug(f"Connection to {self.host}:{self.port} is stale")
                    break
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.debug(f"Error reading messages from {self.host}:{self.port}: {e}")
                break
        
        await self.close()
    
    async def _handle_message(self, data: bytes) -> None:
        """Process a received message"""
        result = PeerProtocol.decode_message(data)
        if result is None:
            return
        
        msg_type, payload = result
        
        if msg_type is None:
            # Keep-alive
            return
        
        if msg_type == MessageType.CHOKE:
            self.state.am_choked = True
            if self.on_peer_state_changed:
                self.on_peer_state_changed(self.state)
        
        elif msg_type == MessageType.UNCHOKE:
            self.state.am_choked = False
            if self.on_peer_state_changed:
                self.on_peer_state_changed(self.state)
        
        elif msg_type == MessageType.INTERESTED:
            self.state.peer_interested = True
            if self.on_peer_state_changed:
                self.on_peer_state_changed(self.state)
        
        elif msg_type == MessageType.NOT_INTERESTED:
            self.state.peer_interested = False
            if self.on_peer_state_changed:
                self.on_peer_state_changed(self.state)
        
        elif msg_type == MessageType.HAVE:
            piece_index = PeerProtocol.decode_have(payload)
            if piece_index is not None:
                self.state.add_have(piece_index)
        
        elif msg_type == MessageType.BITFIELD:
            bitfield = PeerProtocol.decode_bitfield(payload)
            self.state.set_bitfield(bitfield, self.num_pieces)
            if self.on_peer_state_changed:
                self.on_peer_state_changed(self.state)
        
        elif msg_type == MessageType.PIECE:
            result = PeerProtocol.decode_piece(payload)
            if result:
                piece_index, block_offset, block_data = result
                # Remove pending request
                self.state.remove_request(piece_index, block_offset, len(block_data))
                self.state.record_success()
                
                if self.on_piece_received:
                    # Create task for async callback
                    if asyncio.iscoroutinefunction(self.on_piece_received):
                        asyncio.create_task(
                            self.on_piece_received(piece_index, block_offset, block_data)
                        )
                    else:
                        # Synchronous callback
                        self.on_piece_received(piece_index, block_offset, block_data)
    
    async def send_keepalive(self) -> None:
        """Send keep-alive message"""
        if self.writer and not self.writer.is_closing():
            keepalive = PeerProtocol.encode_keepalive()
            self.writer.write(keepalive)
            await self.writer.drain()
    
    async def send_choke(self) -> None:
        """Send CHOKE message"""
        await self._send_message(MessageType.CHOKE)
        self.state.peer_choked = True
    
    async def send_unchoke(self) -> None:
        """Send UNCHOKE message"""
        await self._send_message(MessageType.UNCHOKE)
        self.state.peer_choked = False
    
    async def send_interested(self) -> None:
        """Send INTERESTED message"""
        await self._send_message(MessageType.INTERESTED)
        self.state.am_interested = True
    
    async def send_not_interested(self) -> None:
        """Send NOT_INTERESTED message"""
        await self._send_message(MessageType.NOT_INTERESTED)
        self.state.am_interested = False
    
    async def send_request(self, piece_index: int, block_offset: int, block_length: int) -> bool:
        """
        Send REQUEST message.
        
        Returns:
            True if sent successfully
        """
        if self.state.am_choked:
            return False
        
        # Add pending request
        self.state.add_request(piece_index, block_offset, block_length)
        
        message = PeerProtocol.encode_request(piece_index, block_offset, block_length)
        return await self._send_message_data(message)
    
    async def send_cancel(self, piece_index: int, block_offset: int, block_length: int) -> bool:
        """Send CANCEL message"""
        self.state.remove_request(piece_index, block_offset, block_length)
        message = PeerProtocol.encode_cancel(piece_index, block_offset, block_length)
        return await self._send_message_data(message)
    
    async def _send_message(self, msg_type: MessageType) -> bool:
        """Send a simple message (without payload)"""
        message = PeerProtocol.encode_message(msg_type)
        return await self._send_message_data(message)
    
    async def _send_message_data(self, data: bytes) -> bool:
        """Send raw data"""
        if not self.writer or self.writer.is_closing():
            return False
        
        try:
            self.writer.write(data)
            await self.writer.drain()
            return True
        except Exception as e:
            logger.debug(f"Error sending message to {self.host}:{self.port}: {e}")
            return False
    
    def is_connected(self) -> bool:
        """Check if connected"""
        return self._connected
    
    def is_unchoked(self) -> bool:
        """Check if not choked"""
        return not self.state.am_choked
    
    def is_interested(self) -> bool:
        """Check if interested"""
        return self.state.am_interested
    
    async def close(self) -> None:
        """Close connection"""
        self._connected = False
        
        # Cancel tasks
        if self._keepalive_task:
            self._keepalive_task.cancel()
            try:
                await self._keepalive_task
            except asyncio.CancelledError:
                pass
        
        if self._message_reader_task:
            self._message_reader_task.cancel()
            try:
                await self._message_reader_task
            except asyncio.CancelledError:
                pass
        
        # Close TCP connection
        if self.writer:
            try:
                self.writer.close()
                await self.writer.wait_closed()
            except Exception:
                pass
        
        self.reader = None
        self.writer = None
    
    def __repr__(self) -> str:
        return f"PeerConnection({self.host}:{self.port}, connected={self._connected})"
