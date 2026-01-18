import urllib.parse
import urllib.request
import struct
import socket
import logging
from typing import List, Tuple, Optional, Dict, Any
from dataclasses import dataclass
from metainfo.torrent import Torrent

logger = logging.getLogger(__name__)


@dataclass
class TrackerResponse:
    """Tracker response"""
    interval: int  # Interval in seconds until next announce
    complete: int  # Number of seeders
    incomplete: int  # Number of leechers
    peers: List[Tuple[str, int]]  # List of (ip, port)
    warning: Optional[str] = None
    min_interval: Optional[int] = None
    tracker_id: Optional[str] = None


class HTTPTracker:
    """
    Client for HTTP tracker communication.
    Performs announce and parses response (compact or list format).
    """
    
    def __init__(self, torrent: Torrent, peer_id: bytes, port: int = 6881):
        """
        Initialize tracker client.
        
        Args:
            torrent: Torrent instance
            peer_id: This client's ID (20 bytes)
            port: Port this client is listening on
        """
        self.torrent = torrent
        self.peer_id = peer_id
        self.port = port
        self.announce_url = torrent.announce
    
    def announce(self,
                 event: str = 'started',
                 downloaded: int = 0,
                 uploaded: int = 0,
                 left: int = None) -> Optional[TrackerResponse]:
        """
        Announce to tracker.
        
        Args:
            event: 'started', 'stopped', 'completed', or 'empty'
            downloaded: Bytes downloaded
            uploaded: Bytes uploaded
            left: Bytes remaining (None = use total_length)
        
        Returns:
            TrackerResponse or None if failed
        """
        if left is None:
            left = self.torrent.total_length
        
        # Build URL with parameters
        params = {
            'info_hash': self.torrent.infohash_bytes,
            'peer_id': self.peer_id,
            'port': self.port,
            'uploaded': uploaded,
            'downloaded': downloaded,
            'left': left,
            'compact': 1,  # Prefer compact format
            'event': event,
        }
        
        # Build query string
        query_parts = []
        for key, value in params.items():
            if isinstance(value, bytes):
                # URL encode bytes
                encoded = urllib.parse.quote_from_bytes(value)
            else:
                encoded = str(value)
            query_parts.append(f"{key}={encoded}")
        
        query_string = '&'.join(query_parts)
        url = f"{self.announce_url}?{query_string}"
        
        try:
            # Make HTTP request
            req = urllib.request.Request(url)
            req.add_header('User-Agent', 'BitTorrent-Client/1.0')
            
            with urllib.request.urlopen(req, timeout=30) as response:
                data = response.read()
                
                # Parse bencoded response
                return self._parse_response(data)
                
        except urllib.error.URLError as e:
            logger.debug(f"Error announcing to tracker {self.announce_url}: {e}")
            return None
        except Exception as e:
            logger.debug(f"Unexpected error in tracker announce: {e}")
            return None
    
    def _parse_response(self, data: bytes) -> Optional[TrackerResponse]:
        """
        Parse bencoded tracker response.
        
        Format:
        {
            'interval': int,
            'complete': int,
            'incomplete': int,
            'peers': bytes (compact) or list (list),
            ...
        }
        """
        from metainfo.bencode import BencodeDecoder
        
        try:
            decoder = BencodeDecoder(data)
            response_dict = decoder.decode()
            
            if not isinstance(response_dict, dict):
                return None
            
            # Extract required fields
            interval = response_dict.get(b'interval', 1800)
            complete = response_dict.get(b'complete', 0)
            incomplete = response_dict.get(b'incomplete', 0)
            
            # Parse peers (can be compact or list)
            peers = self._parse_peers(response_dict.get(b'peers', b''))
            
            # Optional fields
            warning = response_dict.get(b'warning')
            if warning:
                warning = warning.decode('utf-8', errors='ignore')
            
            min_interval = response_dict.get(b'min interval')
            tracker_id = response_dict.get(b'tracker id')
            if tracker_id:
                tracker_id = tracker_id.decode('utf-8', errors='ignore')
            
            return TrackerResponse(
                interval=interval,
                complete=complete,
                incomplete=incomplete,
                peers=peers,
                warning=warning,
                min_interval=min_interval,
                tracker_id=tracker_id
            )
            
        except Exception as e:
            logger.debug(f"Error parsing tracker response: {e}")
            return None
    
    def _parse_peers(self, peers_data: Any) -> List[Tuple[str, int]]:
        """
        Parse peer list.
        Supports compact format (bytes) and list format (list).
        
        Compact format: <ip1><port1><ip2><port2>...
        List format: [{'ip': str, 'port': int}, ...]
        """
        peers = []
        
        if isinstance(peers_data, bytes):
            # Compact format
            # Each peer: 4 bytes IP (big-endian) + 2 bytes port (big-endian)
            peer_size = 6
            if len(peers_data) % peer_size != 0:
                return peers
            
            for i in range(0, len(peers_data), peer_size):
                peer_bytes = peers_data[i:i + peer_size]
                ip_bytes = peer_bytes[:4]
                port_bytes = peer_bytes[4:6]
                
                # Convert IP
                ip = socket.inet_ntoa(ip_bytes)
                
                # Convert port
                port = struct.unpack('>H', port_bytes)[0]
                
                peers.append((ip, port))
        
        elif isinstance(peers_data, list):
            # List format
            for peer_dict in peers_data:
                if isinstance(peer_dict, dict):
                    ip = peer_dict.get(b'ip')
                    port = peer_dict.get(b'port')
                    
                    if ip and port is not None:
                        if isinstance(ip, bytes):
                            ip = ip.decode('utf-8', errors='ignore')
                        peers.append((ip, port))
        
        return peers
