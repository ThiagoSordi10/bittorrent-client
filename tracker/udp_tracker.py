import socket
import struct
import time
import random
import logging
from typing import List, Tuple, Optional
from dataclasses import dataclass
from metainfo.torrent import Torrent
from .http_tracker import TrackerResponse

logger = logging.getLogger(__name__)


class UDPTracker:
    """
    Client for UDP tracker communication.
    Implements BitTorrent UDP tracker protocol.
    """
    
    # UDP tracker protocol
    PROTOCOL_ID = 0x41727101980  # Protocol magic number
    
    # Action IDs
    ACTION_CONNECT = 0
    ACTION_ANNOUNCE = 1
    ACTION_SCRAPE = 2
    ACTION_ERROR = 3
    
    # Timeouts
    CONNECT_TIMEOUT = 15.0
    ANNOUNCE_TIMEOUT = 15.0
    MAX_RETRIES = 3
    
    def __init__(self, torrent: Torrent, peer_id: bytes, port: int = 6881, tracker_url: str = None):
        """
        Initialize UDP tracker client.
        
        Args:
            torrent: Torrent instance
            peer_id: This client's ID (20 bytes)
            port: Port this client is listening on
            tracker_url: Tracker URL (if None, uses torrent.announce)
        """
        self.torrent = torrent
        self.peer_id = peer_id
        self.port = port
        
        # Parse tracker URL
        if tracker_url is None:
            tracker_url = torrent.announce
        
        self.tracker_url = tracker_url
        self.host, self.port_tracker = self._parse_tracker_url(tracker_url)
        
        if not self.host:
            raise ValueError(f"Invalid UDP tracker URL: {tracker_url}")
        
        self.connection_id = None
        self.connection_id_time = 0
        self.connection_id_ttl = 60  # Connection ID valid for 60 seconds
    
    def _parse_tracker_url(self, url: str) -> Tuple[Optional[str], int]:
        """
        Parse UDP tracker URL.
        Format: udp://hostname:port or udp://ip:port
        
        Returns:
            Tuple (host, port) or (None, 0) if invalid
        """
        if not url.startswith('udp://'):
            return (None, 0)
        
        # Remove protocol
        url = url[6:]
        
        # Separate host and port
        if ':' in url:
            parts = url.rsplit(':', 1)
            host = parts[0]
            try:
                port = int(parts[1])
                return (host, port)
            except ValueError:
                return (None, 0)
        
        return (None, 0)
    
    def _create_socket(self) -> socket.socket:
        """Create UDP socket"""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(self.CONNECT_TIMEOUT)
        return sock
    
    def _send_connect_request(self, sock: socket.socket, transaction_id: int) -> bool:
        """
        Send connect request to tracker.
        
        Format:
        Offset  Size            Name            Value
        0       64-bit integer  connection_id   0x41727101980
        4       32-bit integer  action          0 (connect)
        8       32-bit integer  transaction_id  random
        """
        try:
            message = struct.pack('>QII', self.PROTOCOL_ID, self.ACTION_CONNECT, transaction_id)
            sock.sendto(message, (self.host, self.port_tracker))
            return True
        except Exception as e:
            logger.debug(f"Error sending connect request: {e}")
            return False
    
    def _receive_connect_response(self, sock: socket.socket, transaction_id: int) -> Optional[int]:
        """
        Receive connect response from tracker.
        
        Format:
        Offset  Size            Name            Value
        0       32-bit integer  action          0 (connect)
        4       32-bit integer  transaction_id  same as request
        8       64-bit integer  connection_id   new connection_id
        """
        try:
            data, addr = sock.recvfrom(16)
            if len(data) < 16:
                return None
            
            action, trans_id, connection_id = struct.unpack('>IIQ', data)
            
            if action != self.ACTION_CONNECT:
                return None
            
            if trans_id != transaction_id:
                return None
            
            return connection_id
        except socket.timeout:
            return None
        except Exception as e:
            logger.debug(f"Error receiving connect response: {e}")
            return None
    
    def _connect(self) -> bool:
        """
        Connect to tracker and obtain connection_id.
        
        Returns:
            True if connected successfully
        """
        # Check if connection_id is still valid
        if (self.connection_id and 
            time.time() - self.connection_id_time < self.connection_id_ttl):
            return True
        
        sock = self._create_socket()
        
        try:
            transaction_id = random.randint(0, 0xFFFFFFFF)
            
            # Try up to MAX_RETRIES times
            for attempt in range(self.MAX_RETRIES):
                if not self._send_connect_request(sock, transaction_id):
                    continue
                
                connection_id = self._receive_connect_response(sock, transaction_id)
                if connection_id:
                    self.connection_id = connection_id
                    self.connection_id_time = time.time()
                    return True
                
                # Timeout - try again with new transaction_id
                transaction_id = random.randint(0, 0xFFFFFFFF)
            
            return False
            
        finally:
            sock.close()
    
    def announce(self,
                 event: int = 0,  # 0=none, 1=completed, 2=started, 3=stopped
                 downloaded: int = 0,
                 uploaded: int = 0,
                 left: int = None) -> Optional[TrackerResponse]:
        """
        Announce to UDP tracker.
        
        Args:
            event: 0=none, 1=completed, 2=started, 3=stopped
            downloaded: Bytes downloaded
            uploaded: Bytes uploaded
            left: Bytes remaining (None = use total_length)
        
        Returns:
            TrackerResponse or None if failed
        """
        if left is None:
            left = self.torrent.total_length
        
        # Connect first
        if not self._connect():
            return None
        
        sock = self._create_socket()
        
        try:
            transaction_id = random.randint(0, 0xFFFFFFFF)
            
            # Build announce request
            # Offset  Size            Name            Value
            # 0       64-bit integer  connection_id   connection_id from connect
            # 8       32-bit integer  action          1 (announce)
            # 12      32-bit integer  transaction_id  random
            # 16      20-byte string  info_hash       torrent info_hash
            # 36      20-byte string  peer_id         this client's peer_id
            # 56      64-bit integer  downloaded      bytes downloaded
            # 64      64-bit integer  left            bytes remaining
            # 72      64-bit integer  uploaded        bytes uploaded
            # 80      32-bit integer  event           0=none, 1=completed, 2=started, 3=stopped
            # 84      32-bit integer  IP address      0 (use peer's IP)
            # 88      32-bit integer  key             random
            # 92      32-bit integer  num_want        number of peers wanted
            # 96      16-bit integer  port            this client's port
            
            key = random.randint(0, 0xFFFFFFFF)
            num_want = 50  # Number of peers we want (50 is a good default)
            
            # Ensure values are within limits
            downloaded = max(0, min(downloaded, 0xFFFFFFFFFFFFFFFF))  # 64-bit max
            left = max(0, min(left, 0xFFFFFFFFFFFFFFFF))  # 64-bit max
            uploaded = max(0, min(uploaded, 0xFFFFFFFFFFFFFFFF))  # 64-bit max
            
            message = struct.pack(
                '>QII20s20sQQQIIIIH',
                self.connection_id,
                self.ACTION_ANNOUNCE,
                transaction_id,
                self.torrent.infohash_bytes,
                self.peer_id,
                downloaded,
                left,
                uploaded,
                event,
                0,  # IP address (0 = use peer's IP)
                key,
                num_want,
                self.port
            )
            
            # Send request
            sock.sendto(message, (self.host, self.port_tracker))
            
            # Receive response
            sock.settimeout(self.ANNOUNCE_TIMEOUT)
            data, addr = sock.recvfrom(4096)
            
            if len(data) < 20:
                return None
            
            # Parse response
            # Offset  Size            Name            Value
            # 0       32-bit integer  action          1 (announce)
            # 4       32-bit integer  transaction_id  same as request
            # 8       32-bit integer  interval        seconds until next announce
            # 12      32-bit integer  leechers        number of leechers
            # 16      32-bit integer  seeders         number of seeders
            # 20+      6*N bytes      peers           peer list (compact format)
            
            action, trans_id, interval, leechers, seeders = struct.unpack('>IIIII', data[:20])
            
            if action != self.ACTION_ANNOUNCE:
                if action == self.ACTION_ERROR:
                    # Parse error message
                    error_msg = data[8:].decode('utf-8', errors='ignore')
                    logger.debug(f"Tracker error: {error_msg}")
                return None
            
            if trans_id != transaction_id:
                return None
            
            # Parse peers (compact format: 6 bytes per peer)
            peers_data = data[20:]
            peers = []
            
            if len(peers_data) % 6 == 0:
                for i in range(0, len(peers_data), 6):
                    ip_bytes = peers_data[i:i+4]
                    port_bytes = peers_data[i+4:i+6]
                    
                    ip = socket.inet_ntoa(ip_bytes)
                    port = struct.unpack('>H', port_bytes)[0]
                    
                    peers.append((ip, port))
            
            return TrackerResponse(
                interval=interval,
                complete=seeders,
                incomplete=leechers,
                peers=peers
            )
            
        except socket.timeout:
            return None
        except Exception as e:
            logger.debug(f"Error in UDP announce: {e}")
            return None
        finally:
            sock.close()
